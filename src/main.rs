//! JDM2 and JDM5 statistical move streams. Python handles PGN formatting,
//! file boundaries, game order, compression of side data and checksums.
mod coder;
mod model;
mod model_v5;
use anyhow::{bail, ensure, Context, Result};
use rayon::prelude::*;
use shakmaty::{
    san::{San, SanPlus},
    uci::UciMove,
    Chess, Move, Position,
};
use std::io::{self, Read, Write};

const BLOCK: usize = 1024;
const MAX_PLIES: usize = 4096;
const LITERAL: u16 = 65535;

fn parse(text: &str) -> Option<Vec<Move>> {
    let mut pos = Chess::default();
    let mut moves = vec![];
    for s in text.split_ascii_whitespace() {
        if moves.len() >= MAX_PLIES {
            return None;
        }
        let m = San::from_ascii(s.as_bytes()).ok()?.to_move(&pos).ok()?;
        pos.play_unchecked(&m);
        moves.push(m);
    }
    Some(moves)
}
fn render(line: &[Move]) -> String {
    let mut pos = Chess::default();
    let mut out = String::with_capacity(line.len() * 5);
    for m in line {
        if !out.is_empty() {
            out.push(' ')
        }
        SanPlus::from_move_and_play_unchecked(&mut pos, m).append_to_string(&mut out);
    }
    out
}
fn ordered(pos: &Chess) -> shakmaty::MoveList {
    let mut legal = pos.legal_moves();
    legal.sort_unstable_by_key(|m| {
        (m.from().unwrap() as u32) * 512
            + (m.to() as u32) * 8
            + m.promotion().map_or(0, |r| r as u32)
    });
    legal
}

// The model is part of the wire format. Never change the predictor used
// for a published stream ID. Both profiles share framing and move ordering.
type Cdf<const N: usize> = fn(&Chess, &shakmaty::MoveList, &[Move], &[i8; N], &mut Vec<u64>);
fn pack<const N: usize>(
    text: &str,
    block: usize,
    train: fn(&[Vec<Move>]) -> [i8; N],
    cdf: Cdf<N>,
) -> Result<Vec<u8>> {
    let entries: Vec<_> = text.lines().collect();
    ensure!(entries.len() <= 1_000_000, "too many unique lines");
    // Some scoresheets annotate a mate with + or no suffix. Preserve that
    // spelling. Store unexpected SAN directly, never drop a game.
    let (lines, variants): (Vec<_>, Vec<_>) = entries
        .par_iter()
        .map(|&s| {
            if let Some(ms) = parse(s) {
                let exact = render(&ms);
                if exact == s {
                    return (ms, 0u16);
                }
                if let Some(stem) = exact.strip_suffix('#') {
                    if s.strip_suffix('+') == Some(stem) {
                        return (ms, 1);
                    }
                    if s == stem {
                        return (ms, 2);
                    }
                }
            }
            (vec![], 3)
        })
        .unzip();
    ensure!(
        lines.iter().map(Vec::len).sum::<usize>() <= 50_000_000,
        "too many plies"
    );
    let mut meta = (entries.len() as u32).to_le_bytes().to_vec();
    let mut prefixes = vec![];
    let mut literals = 0;
    for (i, line) in lines.iter().enumerate() {
        if variants[i] == 3 {
            prefixes.push(0);
            meta.extend(LITERAL.to_le_bytes());
            meta.extend(u16::try_from(entries[i].len())?.to_le_bytes());
            meta.extend(entries[i].as_bytes());
            literals += 1;
        } else {
            let n = if i % block == 0 {
                0
            } else {
                line.iter()
                    .zip(&lines[i - 1])
                    .take_while(|(a, b)| a == b)
                    .count()
            };
            prefixes.push(n);
            meta.extend((n as u16).to_le_bytes());
            meta.extend(((line.len() as u16 - n as u16) | (variants[i] << 14)).to_le_bytes());
        }
    }
    let weights = train(&lines);
    meta.extend(weights.map(|v| v as u8));
    let blocks: Vec<_> = lines
        .par_chunks(block)
        .enumerate()
        .map(|(b, chunk)| {
            let mut enc = coder::Encoder::new();
            let mut dist = vec![];
            for (i, line) in chunk.iter().enumerate() {
                let mut pos = Chess::default();
                for (ply, m) in line.iter().enumerate() {
                    if ply >= prefixes[b * block + i] {
                        let legal = ordered(&pos);
                        cdf(&pos, &legal, &line[..ply], &weights, &mut dist);
                        enc.put(&dist, legal.iter().position(|x| x == m).unwrap());
                    }
                    pos.play_unchecked(m);
                }
            }
            enc.finish()
        })
        .collect();
    let mut out = (meta.len() as u32).to_le_bytes().to_vec();
    out.extend(meta);
    for block in blocks {
        out.extend((block.len() as u32).to_le_bytes());
        out.extend(block);
    }
    eprintln!(
        "{} distinct lines, {} literals, {} plies shared by prefix",
        entries.len(),
        literals,
        prefixes.iter().sum::<usize>()
    );
    Ok(out)
}

fn take<'a>(input: &mut &'a [u8], len: usize) -> Result<&'a [u8]> {
    ensure!(input.len() >= len, "truncated stream");
    let (x, rest) = input.split_at(len);
    *input = rest;
    Ok(x)
}
fn word(input: &mut &[u8]) -> Result<usize> {
    Ok(u32::from_le_bytes(take(input, 4)?.try_into()?) as usize)
}
fn short(input: &mut &[u8]) -> Result<u16> {
    Ok(u16::from_le_bytes(take(input, 2)?.try_into()?))
}

fn unpack<const N: usize>(mut data: &[u8], block: usize, cdf: Cdf<N>) -> Result<Vec<u8>> {
    let n = word(&mut data)?;
    let mut meta = take(&mut data, n)?;
    let count = word(&mut meta)?;
    ensure!(count <= 1_000_000, "excessive line count");
    let mut rows = Vec::new();
    let mut plies = 0;
    for _ in 0..count {
        let prefix = short(&mut meta)?;
        let suffix = short(&mut meta)?;
        let literal = if prefix == LITERAL {
            take(&mut meta, suffix as usize)?
        } else {
            let len = prefix as usize + (suffix & 16383) as usize;
            plies += len;
            ensure!(
                len <= MAX_PLIES && suffix >> 14 < 3 && plies <= 50_000_000,
                "invalid length"
            );
            &[][..]
        };
        rows.push((prefix, suffix, literal));
    }
    ensure!(meta.len() == N, "invalid model");
    let weights: [i8; N] = std::array::from_fn(|i| meta[i] as i8);
    let mut blocks = vec![];
    for _ in rows.chunks(block) {
        let bytes = word(&mut data)?;
        blocks.push(take(&mut data, bytes)?);
    }
    ensure!(data.is_empty(), "trailing data");
    let decoded: Result<Vec<Vec<u8>>> = blocks
        .par_iter()
        .zip(rows.par_chunks(block))
        .map(|(block, chunk)| {
            let mut dec = coder::Decoder::new(block);
            let mut line: Vec<Move> = vec![];
            let mut buf = vec![];
            let mut dist = vec![];
            for &(prefix, suffix, raw) in chunk {
                if prefix == LITERAL {
                    line.clear();
                    buf.extend(raw);
                    buf.push(b'\n');
                    continue;
                }
                ensure!(prefix as usize <= line.len(), "bad prefix");
                line.truncate(prefix as usize);
                let mut pos = Chess::default();
                for m in &line {
                    pos.play_unchecked(m)
                }
                for _ in 0..(suffix & 16383) {
                    let legal = ordered(&pos);
                    cdf(&pos, &legal, &line, &weights, &mut dist);
                    let m = &legal[dec.get(&dist)?];
                    pos.play_unchecked(m);
                    line.push(m.clone());
                }
                let mut san = render(&line);
                if suffix >> 14 != 0 {
                    ensure!(san.pop() == Some('#'), "invalid mate flag");
                    if suffix >> 14 == 1 {
                        san.push('+')
                    }
                }
                buf.extend(san.as_bytes());
                buf.push(b'\n');
            }
            Ok(buf)
        })
        .collect();
    Ok(decoded?.concat())
}

// Reproduce the original Python JDM1 benchmark, including the ten bytes
// per game. This mode is strictly for comparison on standard legal games.
fn key(m: &Move) -> (u8, u8, u8) {
    if let UciMove::Normal {
        from,
        to,
        promotion,
    } = UciMove::from_standard(m)
    {
        let sq = |s: shakmaty::Square| (s.file() as u8) * 8 + s.rank() as u8;
        (sq(from), sq(to), promotion.map_or(0, |p| p.char() as u8))
    } else {
        unreachable!()
    }
}
fn v1(text: &str) -> Result<Vec<u8>> {
    let lines: Vec<_> = text.lines().collect();
    let rows: Result<Vec<_>> = lines
        .par_iter()
        .enumerate()
        .map(|(idx, s)| {
            let line = parse(s)
                .with_context(|| format!("nonstandard or invalid SAN on line {}", idx + 1))?;
            let mut out = b"JDM1".to_vec();
            out.extend((line.len() as u16).to_be_bytes());
            let mut crc = crc32fast::Hasher::new();
            crc.update(b"standard rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w HAha - 0 1");
            let mut pos = Chess::default();
            let (mut pending, mut bits) = (0u32, 0u32);
            let mut uci = vec![];
            for m in line {
                let legal = pos.legal_moves();
                let width = legal.len().next_power_of_two().ilog2();
                let target = key(&m);
                let rank = legal.iter().filter(|other| key(other) < target).count();
                pending += width;
                bits = (bits << width) | rank as u32;
                if pending >= 8 {
                    pending -= 8;
                    out.push((bits >> pending) as u8);
                    bits &= (1 << pending) - 1;
                }
                uci.push(b' ');
                UciMove::from_standard(&m).append_ascii_to(&mut uci);
                pos.play_unchecked(&m);
            }
            if pending > 0 {
                out.push((bits << (8 - pending)) as u8)
            }
            crc.update(&uci);
            out.extend(crc.finalize().to_be_bytes());
            Ok(out)
        })
        .collect();
    Ok(rows?.concat())
}

// Local binary pipes keep a single worker alive across independent reads.
// Each request contains just one block, truncated after the requested row.
fn serve() -> Result<()> {
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    loop {
        let mut header = [0u8; 4];
        input.read_exact(&mut header)?;
        let size = u32::from_le_bytes(header) as usize;
        if size == 0 {
            break;
        }
        ensure!(size <= 64 * 1024 * 1024, "oversized record block");
        let mut bytes = vec![0; size];
        input.read_exact(&mut bytes)?;
        let decoded = unpack(&bytes, BLOCK, model::cdf)?;
        // Only return the requested line. An empty SAN line is legitimate.
        let last = decoded
            .strip_suffix(b"\n")
            .context("missing row")?
            .rsplit(|&x| x == b'\n')
            .next()
            .unwrap();
        output.write_all(&u32::try_from(last.len())?.to_le_bytes())?;
        output.write_all(last)?;
        output.flush()?;
    }
    Ok(())
}

fn main() -> Result<()> {
    let mode = std::env::args().nth(1);
    if mode.as_deref() == Some("serve") {
        return serve();
    }
    let block = std::env::args()
        .nth(2)
        .map(|s| s.parse::<usize>())
        .transpose()?
        .unwrap_or(BLOCK);
    ensure!(
        block.is_power_of_two() && block <= BLOCK,
        "invalid restart interval"
    );
    let mut bytes = vec![];
    io::stdin().read_to_end(&mut bytes)?;
    let result = match mode.as_deref() {
        Some("pack") => pack(
            std::str::from_utf8(&bytes)?,
            block,
            model::train,
            model::cdf,
        )?,
        Some("unpack") => unpack(&bytes, block, model::cdf)?,
        Some("pack5") => pack(
            std::str::from_utf8(&bytes)?,
            block,
            model_v5::train,
            model_v5::cdf,
        )?,
        Some("unpack5") => unpack(&bytes, block, model_v5::cdf)?,
        Some("v1") => v1(std::str::from_utf8(&bytes)?)?,
        _ => bail!("internal codec: use jdm.py for PGN files"),
    };
    io::stdout().write_all(&result)?;
    Ok(())
}
#[test]
fn round_trip() {
    let input = "e4 e5 Nf3 Nc6\ne4 e5 Nf3 Nf6\nf3 e5 g4 Qh4+\ninvalid line\n\n";
    for block in [1, 2, 4, 16, 1024] {
        let packed = pack(input, block, model::train, model::cdf).unwrap();
        assert_eq!(
            unpack(&packed, block, model::cdf).unwrap(),
            input.as_bytes()
        );
        assert!(unpack(&packed[..packed.len() - 1], block, model::cdf).is_err());
        let dense = pack(input, block, model_v5::train, model_v5::cdf).unwrap();
        assert_eq!(
            unpack(&dense, block, model_v5::cdf).unwrap(),
            input.as_bytes()
        );
        assert!(unpack(&dense, block, model::cdf).is_err());
    }
}
