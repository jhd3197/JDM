//! Pure WebAssembly entry points. JavaScript handles the container and reads
//! only the requested pages. The actual move CDF and range decoder are shared
//! with the native JDM implementation.
#[allow(dead_code)]
#[path = "../../src/coder.rs"]
mod coder;
#[allow(dead_code)]
#[path = "../../src/model.rs"]
mod model;

use anyhow::{ensure, Context, Result};
use lzma_rust2::XzReader;
use shakmaty::{san::SanPlus, Chess, Move, Position};
use std::io::Read;
use wasm_bindgen::prelude::*;

const MAX_PAGE: usize = 16 * 1024 * 1024;

#[wasm_bindgen]
pub fn unxz(data: &[u8]) -> Result<Vec<u8>, JsError> {
    // Current JDI3 pages are a single XZ stream produced by Python's preset
    // 6, with one LZMA2 filter and an 8 MiB dictionary.
    if data.len() < 24 || data[12..17] != [2, 0, 0x21, 1, 22] {
        return Err(JsError::new("Expected a JDI3 XZ page (preset 6)"));
    }
    let mut out = vec![];
    let mut reader = XzReader::new(data, false).take((MAX_PAGE + 1) as u64);
    reader.read_to_end(&mut out)?;
    if out.len() > MAX_PAGE || !reader.into_inner().into_inner().is_empty() {
        return Err(JsError::new("Oversized or trailing XZ data"));
    }
    Ok(out)
}

fn take<'a>(input: &mut &'a [u8], len: usize) -> Result<&'a [u8]> {
    ensure!(input.len() >= len, "Truncated JDI3 row data");
    let (front, rest) = input.split_at(len);
    *input = rest;
    Ok(front)
}

fn decode_row(weights: &[u8], mut rows: &[u8], stream: &[u8]) -> Result<Vec<u8>> {
    ensure!(weights.len() == model::DIM, "Invalid JDI3 model");
    let model: model::Model = std::array::from_fn(|i| weights[i] as i8);
    let mut decoder = coder::Decoder::new(stream);
    let mut moves: Vec<Move> = Vec::new();
    let mut dist = vec![];
    for _ in 0..128 {
        let prefix = u16::from_le_bytes(take(&mut rows, 2)?.try_into()?) as usize;
        let suffix = u16::from_le_bytes(take(&mut rows, 2)?.try_into()?) as usize;
        if prefix == 65535 {
            let literal = take(&mut rows, suffix)?;
            if rows.is_empty() {
                return Ok(literal.to_vec());
            }
            moves.clear();
            continue;
        }
        let variant = suffix >> 14;
        let length = suffix & 0x3fff;
        ensure!(
            prefix <= moves.len() && prefix + length <= 4096 && variant < 3,
            "Invalid JDI3 row"
        );
        moves.truncate(prefix);
        let mut pos = Chess::default();
        for mv in &moves {
            pos.play_unchecked(mv)
        }
        for _ in 0..length {
            let mut legal = pos.legal_moves();
            legal.sort_unstable_by_key(|m| {
                m.from().unwrap() as u32 * 512
                    + m.to() as u32 * 8
                    + m.promotion().map_or(0, |r| r as u32)
            });
            model::cdf(&pos, &legal, &moves, &model, &mut dist);
            let next = legal
                .get(decoder.get(&dist)?)
                .context("Invalid move index")?;
            pos.play_unchecked(next);
            moves.push(next.clone());
        }
        if rows.is_empty() {
            let mut san = String::new();
            let mut board = Chess::default();
            for mv in &moves {
                if !san.is_empty() {
                    san.push(' ')
                }
                SanPlus::from_move_and_play_unchecked(&mut board, mv).append_to_string(&mut san);
            }
            if variant != 0 {
                ensure!(san.pop() == Some('#'), "Invalid mate spelling");
                if variant == 1 {
                    san.push('+')
                }
            }
            return Ok(san.into_bytes());
        }
    }
    anyhow::bail!("Too many rows in JDI3 restart block")
}

#[wasm_bindgen]
pub fn san(weights: &[u8], rows: &[u8], stream: &[u8]) -> Result<Vec<u8>, JsError> {
    decode_row(weights, rows, stream).map_err(|err| JsError::new(&err.to_string()))
}
