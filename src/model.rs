//! Sparse conditional logit model. Only the encoder trains. The archive
//! includes its quantized weights, so decoding needs no floating point.
use rayon::prelude::*;
use shakmaty::{attacks, Bitboard, Board, Chess, Color, Move, MoveList, Position, Role, Square};

pub const DIM: usize = 6144;
pub type Model = [i8; DIM];
type Keys = [usize; 28];

fn value(role: Role) -> i32 {
    [0, 1, 3, 3, 5, 9, 30][role as usize]
}

// Approximate static exchange on a square using least-valuable attackers.
// We only use it as a statistical feature, so pinned pieces are OK.
fn exchange(b: &Board, occ: Bitboard, side: Color, sq: Square, victim: i32, depth: u8) -> i32 {
    if depth == 0 {
        return 0;
    }
    let attackers = b.attacks_to(sq, side, occ) & occ;
    if !attackers.any() {
        return 0;
    }
    for role in [
        Role::Pawn,
        Role::Knight,
        Role::Bishop,
        Role::Rook,
        Role::Queen,
        Role::King,
    ] {
        if let Some(from) = (attackers & b.by_role(role)).first() {
            return (victim - exchange(b, occ.without(from), !side, sq, value(role), depth - 1))
                .max(0);
        }
    }
    0
}
fn bucket(v: i32) -> usize {
    match v {
        ..=-5 => 0,
        -4..=-2 => 1,
        -1 => 2,
        0 => 3,
        1 => 4,
        2..=4 => 5,
        _ => 6,
    }
}

fn features(pos: &Chess, moves: &MoveList, history: &[Move], mut visit: impl FnMut(Keys)) {
    let b = pos.board();
    let us = pos.turn();
    let them = !us;
    let king = b.king_of(them).unwrap();
    let occ = b.occupied();
    let stage = match occ.count() {
        0..=10 => 0,
        11..=18 => 1,
        19..=26 => 2,
        _ => 3,
    };
    let flip = if us == Color::White { 0 } else { 56 };
    let last = history.last().map(|m| m.to());
    let prev = history.iter().rev().nth(1);
    let mut danger = [0; 64];
    let mut loose = Bitboard(0);
    for sq in b.by_color(us).without(b.kings()) {
        let v = exchange(b, occ, them, sq, value(b.role_at(sq).unwrap()), 6);
        danger[sq as usize ^ flip] = v;
        if v > 0 {
            loose.add(sq)
        }
    }
    let friendly_king = b.king_of(us).unwrap();
    let previous_attacks = last.map_or(Bitboard(0), |s| b.attacks_from(s));
    let last_check = pos.is_check();
    for m in moves {
        let from = m.from().unwrap();
        let to = m.to();
        let role = m.role();
        let p = role as usize;
        let victim = m.capture().map_or(0, |r| r as usize);
        let f = from as usize ^ flip;
        let t = to as usize ^ flip;
        let loss = &danger[f];
        let after = occ.without(from);
        let promoted = m.promotion().unwrap_or(role);
        let gain = m.capture().map_or(0, value) + value(promoted) - value(role);
        let reply = if m.is_castle() {
            0
        } else {
            exchange(b, after, them, to, value(promoted), 6)
        };
        let trade = bucket(gain - reply);
        let attack = attacks::attacks(to, promoted.of(us), after);
        let targets = attack & b.by_color(them);
        let check = targets.contains(king);
        let threat = if check {
            5
        } else if (targets & b.queens()).any() {
            4
        } else if (targets & b.rooks()).any() {
            3
        } else if (targets & (b.bishops() | b.knights())).any() {
            2
        } else {
            targets.any() as usize
        };
        let defended = b.attacks_to(to, us, after).without(from).any();
        let attacked = b.attacks_to(to, them, after).any();
        let repeat = (prev.is_some_and(|a| a.to() == from) as usize)
            + (prev.is_some_and(|a| a.to() == from && a.from() == Some(to)) as usize);
        let special = if m.is_castle() {
            6
        } else {
            m.promotion().map_or(0, |r| r as usize)
        };
        let recapture = (last == Some(to)) as usize;
        let mut next = b.clone();
        next.discard_piece_at(from);
        next.set_piece_at(to, promoted.of(us));
        let occupied = next.occupied();
        let mut danger_after = 0;
        let mut saved = 0;
        // Assess threats even when the attacked piece was not moved.
        for sq in loose.without(from) {
            let risk = exchange(
                &next,
                occupied,
                them,
                sq,
                value(next.role_at(sq).unwrap()),
                4,
            );
            saved = saved.max(danger[sq as usize ^ flip] - risk);
            danger_after = danger_after.max(risk);
        }
        let mut win = 0;
        for sq in targets.without(b.kings()) {
            win = win.max(exchange(
                &next,
                occupied,
                us,
                sq,
                value(b.role_at(sq).unwrap()),
                4,
            ));
        }
        let mut exposed = 0;
        let old_attacks = b.attacks_from(from);
        for sq in (old_attacks & b.by_color(us))
            .without(attack | b.kings())
            .without(to)
        {
            if danger[sq as usize ^ flip] == 0 {
                exposed = exposed.max(exchange(
                    &next,
                    occupied,
                    them,
                    sq,
                    value(next.role_at(sq).unwrap()),
                    4,
                ));
            }
        }
        let repeats = history
            .iter()
            .rev()
            .skip(1)
            .step_by(2)
            .take(6)
            .any(|x| x == m);
        let proximity = to.distance(king) as usize;
        let home = to.distance(friendly_king) as usize;
        let mobility = (attack.without(b.by_color(us))).count().min(15);
        let new_targets = targets.without(old_attacks).count().min(3);
        let check_flag = check as usize;
        let last_role = history.last().map_or(0, |x| x.role() as usize);
        visit([
            p * 64 + f,       // 0..448
            448 + p * 64 + t, // 448..896
            896 + stage * 64 + t,
            1152 + stage * 64 + f,
            1408 + p * 49 + victim * 7 + trade,
            1751 + trade * 7 + bucket(*loss),
            1800 + stage * 49 + p * 7 + victim,
            1996 + trade * 6 + threat,
            2038 + p * 6 + threat,
            2080 + stage * 42 + trade * 6 + threat,
            2248 + p * 28 + trade * 4 + 2 * attacked as usize + defended as usize,
            2444 + recapture * 49 + p * 7 + victim,
            2542 + stage * 21 + p * 3 + repeat,
            2626 + special,
            2633 + p * 64 + f.abs_diff(t),
            3081 + p * 49 + bucket(*loss) * 7 + trade,
            3424 + trade * 14 + bucket(win) * 2 + check_flag,
            3522 + trade * 14 + bucket(danger_after) * 2 + check_flag,
            3620 + trade * 14 + bucket(saved) * 2 + check_flag,
            3718 + trade * 14 + bucket(exposed) * 2 + check_flag,
            3816 + stage * 112 + p * 16 + mobility,
            4264 + stage * 56 + p * 8 + proximity,
            4488 + stage * 56 + p * 8 + home,
            4712 + p * 28 + trade * 4 + new_targets,
            4908 + last_check as usize * 49 + p * 7 + victim,
            5006 + p * 28
                + trade * 4
                + repeats as usize * 2
                + previous_attacks.contains(from) as usize,
            5202 + last_role * 49 + p * 7 + victim,
            5545 + stage * 112 + p * 16 + (f / 8 < t / 8) as usize * 8 + t / 8,
        ]);
    }
}

// Per-coordinate scaling (AdaGrad) over a bounded systematic
// sample of the sorted lines. Averaging workers makes encoding parallel.
pub fn train(lines: &[Vec<Move>]) -> Model {
    let n = lines.len().min(20000);
    if n == 0 {
        return [0; DIM];
    }
    let workers = (n / 1000).clamp(1, 12);
    let models: Vec<_> = (0..workers)
        .into_par_iter()
        .map(|w| {
            let mut weights = [0f32; DIM];
            let mut acc = [1f32; DIM];
            let mut batch = Vec::with_capacity(128);
            let mut probs = Vec::with_capacity(128);
            for j in (w..n).step_by(workers) {
                let i = (j * lines.len() + lines.len() / 2) / n;
                let line = &lines[i];
                let mut pos = Chess::default();
                for (ply, chosen) in line.iter().enumerate() {
                    let legal = pos.legal_moves();
                    batch.clear();
                    probs.clear();
                    features(&pos, &legal, &line[..ply], |keys| {
                        let score = keys.iter().map(|&k| weights[k]).sum::<f32>();
                        batch.push(keys);
                        probs.push(score.exp());
                    });
                    let z = probs.iter().sum::<f32>();
                    for (idx, keys) in batch.iter().enumerate() {
                        let d = if &legal[idx] == chosen { 1.0 } else { 0.0 } - probs[idx] / z;
                        for &k in keys {
                            acc[k] += d * d;
                            weights[k] += 0.13 * d / acc[k].sqrt();
                        }
                    }
                    pos.play_unchecked(chosen);
                }
            }
            weights
        })
        .collect();
    std::array::from_fn(|k| {
        let sum = models.iter().map(|m| m[k]).sum::<f32>();
        (sum * 32.0 / workers as f32).round().clamp(-127., 127.) as i8
    })
}

pub fn cdf(pos: &Chess, legal: &MoveList, history: &[Move], model: &Model, dist: &mut Vec<u64>) {
    // Shift by the maximum to keep every symbol representable. Q16
    // recurrence approximates exp(-1/32), with a one-count floor.
    const EXP: [u64; 400] = {
        let mut table = [0; 400];
        let mut v = 1u64 << 32;
        let mut i = 0;
        while i < 400 {
            table[i] = 1 + (v >> 16);
            v = (v * 63520) >> 16;
            i += 1;
        }
        table
    };
    dist.clear();
    dist.push(0);
    let mut max = 0;
    features(pos, legal, history, |keys| {
        let score = (4096 + keys.iter().map(|&k| model[k] as i32).sum::<i32>()) as u64;
        max = max.max(score);
        dist.push(score)
    });
    let mut cum = 0;
    for item in &mut dist[1..] {
        cum += EXP[((max - *item) as usize).min(EXP.len() - 1)];
        *item = cum;
    }
}
