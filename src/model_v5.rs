//! Expanded chess policy for v0.5 archives. The serialized model is a set
//! of integer weights. Preserve key offsets, candidate ordering, score scale
//! and the exact integer decoder for all archives carrying this version.
//!
//! Exchange, pressure and mobility are approximations. They affect coding
//! cost only. The caller generates all legal moves and never prunes one.
use rayon::prelude::*;
use shakmaty::{attacks, Bitboard, Board, Chess, Color, Move, MoveList, Position, Role, Square};

pub const DIM: usize = 14080;
pub type Model = [i8; DIM];
type Keys = [usize; 69];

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

fn local_history(
    prev: Option<&Move>,
    m: &Move,
    moves_ago: Option<&Move>,
    pre_last: Option<&Move>,
    last: Option<Square>,
    attack: Bitboard,
) -> usize {
    let from = m.from().unwrap();
    let to = m.to();
    let same = prev.is_some_and(|p| p.to() == from);
    let repeated = moves_ago.is_some_and(|p| p.to() == from);
    let mirrored = pre_last.is_some_and(|p| p.to() == to);
    let response = last.is_some_and(|sq| attack.contains(sq));
    same as usize + 2 * repeated as usize + 4 * mirrored as usize + 8 * response as usize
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
    let mut pawn_attacks = Bitboard(0);
    let mut own_pawn_attacks = Bitboard(0);
    let ours = b.by_color(us);
    let theirs = b.by_color(them);
    let our_pawns = ours & b.pawns();
    let their_pawns = theirs & b.pawns();
    for sq in their_pawns {
        pawn_attacks |= attacks::pawn_attacks(them, sq);
    }
    for sq in our_pawns {
        own_pawn_attacks |= attacks::pawn_attacks(us, sq);
    }
    let ring = attacks::king_attacks(king);
    let own_ring = attacks::king_attacks(friendly_king);
    let phase =
        ((b.knights() | b.bishops()).count() + 2 * b.rooks().count() + 4 * b.queens().count()) / 6;
    let phase = phase.min(4);
    let rights = pos.castles().castling_rights();
    let moves_ago = history.iter().rev().nth(3);
    let pre_last = history.iter().rev().nth(2);
    let pawn_control =
        |sq| (pawn_attacks.contains(sq) as usize) * 2 + own_pawn_attacks.contains(sq) as usize;
    // Attack maps are shared by every candidate in this position.
    let mut coverage = Bitboard(0);
    let mut outnumbered = Bitboard(0);
    let mut unsafe_squares = Bitboard(0);
    let mut by_minors = Bitboard(0);
    let mut undefended = Bitboard(0);
    let minor = b.knights() | b.bishops();
    for sq in theirs {
        let mask = b.attacks_from(sq);
        outnumbered |= unsafe_squares & mask;
        unsafe_squares |= mask;
        if minor.contains(sq) {
            by_minors |= mask;
        }
    }
    for sq in ours {
        let mask = b.attacks_from(sq);
        coverage |= mask;
    }
    for sq in theirs.without(b.kings()) {
        if b.attacks_to(sq, them, occ).is_empty() {
            undefended.add(sq)
        }
    }
    let enemy_zone = ring.with(king);
    let pinned = (b.rooks_and_queens() & attacks::rook_attacks(king, Bitboard(0)))
        | (b.bishops_and_queens() & attacks::bishop_attacks(king, Bitboard(0)));
    let mut discovered = Bitboard(0);
    for sq in pinned & ours {
        if let Some(s) = (attacks::between(sq, king) & occ).single_square() {
            discovered.add(s)
        }
    }
    let activity = |sq, mask: Bitboard| {
        let safe = mask.without(ours | unsafe_squares);
        let playable = mask.without(
            ours | pawn_attacks
                | (if b.sliders().contains(sq) {
                    by_minors
                } else {
                    Bitboard(0)
                }),
        );
        (safe.count() + playable.count()).min(19)
    };
    let our_center = b.pawns() & ours & Bitboard::CENTER;
    let enemy_contact = theirs & coverage;
    let pushed = stage == 3 && history.len() < 28;
    let last_from = history.last().and_then(|m| m.from());
    let previous_exchange = history.last().is_some_and(|m| m.is_capture());
    let prev_reversed = history
        .iter()
        .rev()
        .nth(2)
        .is_some_and(|x| Some(x.to()) == last_from && x.from() == last);
    let mut pressure = [0usize; 64];
    for sq in ours {
        let sides = b.attacks_to(sq, them, occ).count().min(3);
        let support = b.attacks_to(sq, us, occ).count().min(3);
        pressure[sq as usize] = (sides + 3 - support).min(5);
    }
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
        // Normalize rank from the moving side's perspective. Combine
        // passed, isolated, doubled, connected and protected pawn cues.
        let rank = t / 8;
        let to_file = Bitboard::from_file(to.file());
        let enemy_file = to_file & their_pawns;
        let own_file = to_file & our_pawns;
        let mut pawn_class = 0;
        if role == Role::Pawn {
            let adjacent = (attacks::pawn_attacks(us, to) | attacks::pawn_attacks(them, to))
                .into_iter()
                .fold(Bitboard(0), |mask, sq| {
                    mask | Bitboard::from_file(sq.file())
                });
            let front = if us == Color::White {
                Bitboard(
                    u64::MAX
                        .checked_shl(8 * (to.rank() as u32 + 1))
                        .unwrap_or(0),
                )
            } else {
                Bitboard(
                    u64::MAX
                        .checked_shr(8 * (8 - to.rank() as u32))
                        .unwrap_or(0),
                )
            };
            let passed = !(front & (to_file | adjacent) & their_pawns).any();
            let isolated = !(our_pawns & adjacent).without(from).any();
            let doubled = own_file.without(from).any();
            let contact = (targets & their_pawns).any();
            let covered = own_pawn_attacks.contains(to);
            pawn_class = 1
                + passed as usize
                + 2 * isolated as usize
                + 4 * doubled as usize
                + 8 * contact as usize
                + 16 * covered as usize;
        }
        let open_file = 2 * (own_file.is_empty() as usize) + (enemy_file.is_empty() as usize);
        let previous_mobility = old_attacks.without(ours | pawn_attacks).count().min(15);
        let free = attack.without(ours | pawn_attacks).count().min(15);
        let ring_targets = (ring & attack).count().min(3);
        let retreat = (rank < f / 8) as usize;
        let stationary = (rank == f / 8) as usize;
        let direction = retreat + 2 * stationary;
        let king_step =
            (from.distance(king) as usize + 7 - to.distance(king) as usize).clamp(6, 8) - 6;
        let loses_castling = pos.castles().has_color(us)
            && !m.is_castle()
            && (role == Role::King || rights.contains(from));
        let file_gap = (f % 8).abs_diff(t % 8);
        let route = (file_gap.min(3)) * 8 + (f / 8).abs_diff(rank);
        let opponents = (b.attacks_to(to, them, after) & after).count().min(3);
        let defenders = (b.attacks_to(to, us, after) & after).count().min(3);
        let defended_targets = (attack & ours).without(from).count().min(3);
        let old_threats = (old_attacks & theirs).count().min(3);
        let own_king_zone =
            ((attack & own_ring).count().min(3)) * 2 + own_ring.contains(to) as usize;
        let weak = (danger_after.max(exposed)).max(reply - gain);
        let punishment = bucket(gain - reply.max(danger_after.max(exposed)));
        let against_previous = local_history(prev, m, moves_ago, pre_last, last, attack);
        // Count legal replies for likely direct and discovered checks.
        let tempo = if check || discovered.contains(from) {
            let mut copy = pos.clone();
            copy.play_unchecked(m);
            if copy.is_check() {
                1 + copy.legal_moves().len().min(6)
            } else {
                0
            }
        } else {
            0
        };
        let forks = targets.without(their_pawns | old_attacks | b.kings());
        let new_threats = (targets.without(old_attacks | b.kings())
            & (undefended | b.queens() | b.rooks()))
        .count()
        .min(3);
        let wings = if t % 8 < 3 {
            0
        } else if t % 8 > 4 {
            2
        } else {
            1
        };
        let friendly_wing = (friendly_king.file() as usize >= 4) as usize;
        let enemy_wing = (king.file() as usize >= 4) as usize;
        let weakness = attack & (unsafe_squares.without(coverage) & ours).without(from);
        let retreats = old_attacks.without(attack | b.pawns()) & theirs;
        let helps = attack & ours & outnumbered;
        let future = attack.without(pawn_attacks | unsafe_squares | ours);
        let provokes = if attack.contains(king) {
            0
        } else {
            (attacks::attacks(king, promoted.of(them), next.occupied()) & future)
                .count()
                .min(2)
        };
        let active_change = activity(from, attack) as i32 - activity(from, old_attacks) as i32;
        let flank = (ring & attack).count().min(4);
        let protection = (own_ring & attack).count().min(4);
        let safe_target = (attack & theirs).without(coverage).count().min(3);
        let near_king = (enemy_zone & attack).any();
        let pawn_loss = (old_attacks & our_pawns)
            .without(attack | to)
            .count()
            .min(3);
        let supports = (attack & our_pawns).without(from).count().min(3);
        let defended_for_free = attack & enemy_contact;
        let attacker_class = if pawn_attacks.contains(to) {
            0
        } else if by_minors.contains(to) {
            1
        } else if unsafe_squares.contains(to) {
            2
        } else {
            3
        };
        let homeside = if t % 8 < 4 { 0 } else { 1 };
        let distance_to_center = (t % 8).min(7 - t % 8) + (t / 8).min(7 - t / 8);
        let last_move_pressure = (last.is_some_and(|s| attack.contains(s)) as usize)
            + 2 * (last_from.is_some_and(|s| attack.contains(s)) as usize)
            + 4 * (previous_attacks.contains(from) as usize);
        let center = (attack & Bitboard::CENTER).count().min(3);
        let opened = (attack & our_center).count().min(2);
        let escalates = win > 0 && win > reply;
        let forcing = if tempo > 0 {
            4
        } else if escalates {
            3
        } else if threat > 2 {
            2
        } else if threat > 0 {
            1
        } else {
            0
        };
        // One categorical key per feature family. Keys 0..6144 preserve
        // the original model's feature layout. Additional ranges encode
        // activity, attacking pressure, pawn structure and recent moves.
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
            6144 + p * 16 + pawn_control(from) * 4 + pawn_control(to),
            6256 + stage * 28 + p * 4 + open_file,
            6368 + stage * 28 + p * 4 + ring_targets,
            6480 + p * 8 + own_king_zone,
            6536 + stage * 112 + p * 16 + previous_mobility,
            6984 + stage * 112 + p * 16 + free,
            7432 + p * 16 + opponents * 4 + defenders,
            7544 + p * 16 + defended_targets * 4 + old_threats,
            7656 + p * 32 + route,
            7880 + phase * 21 + p * 3 + direction,
            7985 + phase * 264 + rank * 33 + pawn_class,
            9305 + phase * 46 + king_step,
            9535 + stage * 2 + loses_castling as usize,
            9543 + p * 16 + against_previous,
            9655 + punishment * 14 + bucket(win) * 2 + check_flag,
            9753 + bucket(weak) * 14 + bucket(*loss) * 2 + check_flag,
            9851 + p * 49 + punishment * 7 + victim,
            10194 + phase * 49 + p * 7 + victim,
            10439 + trade * 14 + bucket(win) * 2 + recapture,
            10537 + tempo * 14 + punishment * 2 + (victim != 0) as usize,
            10649 + tempo * 7 + p,
            10705 + p * 16 + forks.count().min(3) * 4 + new_threats,
            10817 + p * 16 + weakness.count().min(3) * 4 + helps.count().min(3),
            10929 + p * 21 + trade * 3 + provokes,
            11076 + p * 64 + stage * 16 + (active_change + 7).clamp(0, 15) as usize,
            11524 + p * 25 + flank * 5 + protection,
            11699 + p * 16 + safe_target * 4 + defended_for_free.count().min(3),
            11811 + p * 16 + pawn_loss * 4 + supports,
            11923 + p * 16 + attacker_class * 4 + stage,
            12035 + p * 28 + stage * 7 + distance_to_center,
            12231 + p * 32 + stage * 8 + last_move_pressure,
            12455 + p * 12 + center * 3 + opened,
            12539 + p * 14 + victim * 2 + previous_exchange as usize,
            12637 + p * 4 + repeats as usize * 2 + prev_reversed as usize,
            12665 + p * 12 + stage * 3 + wings,
            12749 + p * 32 + stage * 8 + friendly_wing * 4 + enemy_wing * 2 + homeside,
            12973 + p * 24 + pressure[from as usize] * 4 + retreats.count().min(3),
            13141 + p * 4 + near_king as usize * 2 + pushed as usize,
            13169 + p * 49 + trade * 7 + bucket(win),
            13512 + p * 16 + pushed as usize * 8 + rank,
            13624 + p * 35 + punishment * 5 + forcing,
        ]);
    }
}

// Per-coordinate scaling (AdaGrad) over a bounded, shuffled
// sample of the sorted lines. Averaging workers makes encoding parallel.
pub fn train(lines: &[Vec<Move>]) -> Model {
    let n = lines.len().min(32000);
    if n == 0 {
        return [0; DIM];
    }
    // Shuffle to avoid bias toward the last openings in lexical order.
    let mut indices: Vec<_> = (0..lines.len()).collect();
    let mut state = 0x9e3779b97f4a7c15u64;
    for i in (1..indices.len()).rev() {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        indices.swap(i, (state % (i + 1) as u64) as usize);
    }
    let workers = (n / 2500).clamp(1, 16);
    let models: Vec<_> = (0..workers)
        .into_par_iter()
        .map(|w| {
            let mut weights = [0f32; DIM];
            let mut acc = [1f32; DIM];
            let mut batch = Vec::with_capacity(128);
            let mut probs = Vec::with_capacity(128);
            for j in (w..n).step_by(workers) {
                let i = indices[j];
                let line = &lines[i];
                let mut pos = Chess::default();
                for (ply, chosen) in line.iter().enumerate() {
                    // Adjacent lines share most opening moves. Downsample
                    // early positions in training to favor the coded suffix.
                    if ply < 10 && j % 10 != 0 {
                        pos.play_unchecked(chosen);
                        continue;
                    }
                    let legal = pos.legal_moves();
                    batch.clear();
                    probs.clear();
                    features(&pos, &legal, &line[..ply], |keys| {
                        let score = keys.iter().map(|&k| weights[k]).sum::<f32>();
                        batch.push(keys);
                        probs.push(score.clamp(-60.0, 60.0).exp());
                    });
                    let z = probs.iter().sum::<f32>();
                    for (idx, keys) in batch.iter().enumerate() {
                        let d = if &legal[idx] == chosen { 1.0 } else { 0.0 } - probs[idx] / z;
                        for &k in keys {
                            acc[k] += d * d;
                            weights[k] += 0.1 * d / acc[k].sqrt();
                        }
                    }
                    pos.play_unchecked(chosen);
                }
            }
            weights
        })
        .collect();
    // Coarser quantization saves side data on short collections.
    let step = match n {
        0..=2000 => 5.0,
        2001..=5000 => 3.0,
        _ => 1.0,
    };
    std::array::from_fn(|k| {
        let sum = models.iter().map(|m| m[k]).sum::<f32>();
        let scaled = (sum * 32.0 / workers as f32).clamp(-127., 127.);
        ((scaled / step).round() * step) as i8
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
    // At most 69 active i8 weights. A common offset keeps scores
    // nonnegative while preserving all pairwise differences.
    let mut max = 0;
    features(pos, legal, history, |keys| {
        let score = (16384 + keys.iter().map(|&k| model[k] as i32).sum::<i32>()) as u64;
        max = max.max(score);
        dist.push(score)
    });
    let mut cum = 0;
    for item in &mut dist[1..] {
        cum += EXP[((max - *item) as usize).min(EXP.len() - 1)];
        *item = cum;
    }
}

#[test]
fn legal_moves_keep_positive_mass() {
    // A poor predictor must never eliminate a possible move. Exercise
    // quantization extremes, checks, promotions and castling.
    let weights: Model = std::array::from_fn(|i| if i % 2 == 0 { i8::MIN } else { i8::MAX });
    let mut dist = vec![];
    for moves in [
        "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O",
        "a4 h5 a5 h4 a6 h3 axb7 hxg2 bxa8=N",
        "e4 a6 e5 d5 exd6",
        "f3 e5 g4 Qh4#",
    ] {
        let mut pos = Chess::default();
        let mut history = vec![];
        for token in moves.split_ascii_whitespace() {
            let legal = pos.legal_moves();
            features(&pos, &legal, &history, |keys| {
                assert!(keys.is_sorted());
                assert!(keys.iter().all(|&key| key < DIM));
            });
            cdf(&pos, &legal, &history, &weights, &mut dist);
            assert_eq!(dist.len(), legal.len() + 1);
            assert_eq!(dist[0], 0);
            assert!(dist.windows(2).all(|w| w[0] < w[1]));
            let san = shakmaty::san::San::from_ascii(token.as_bytes()).unwrap();
            let chosen = san.to_move(&pos).unwrap();
            pos.play_unchecked(&chosen);
            history.push(chosen);
        }
    }
}
