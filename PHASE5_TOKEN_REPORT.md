# Laporan Konsumsi Token — pasca Fase 5

Tanggal: 29 Des 2026. Sumber angka: `tasks/*/state.json` dan `evolve-demo/archive.jsonl` (dibaca ulang dari disk, bukan ingatan). Status: **confirmed** untuk angka task/evolve; **unverified** untuk extrapolasi biaya.

## 1. Task harness (fase 1–4), per task

| Task | Status | Attempt | Total token | Input | cache_read |
|---|---|---|---|---|---|
| example | success | 1 | 13.196 | 2.445 | 10.368 |
| example2 | success | 1 | 13.255 | 5.956 | 6.912 |
| tes-pertama | success | 1 | 13.259 | 5.978 | 6.912 |

- ~13 rb token per task, 1 attempt.
- Fase 4 (`--parallel`) tidak mengubah token per task; hanya memangkas wall time (live: 12 dtk vs jumlah elapsed 24 dtk).

## 2. Evolve (fase 5), per panggilan model

Task demo: cetak 5 bilangan prima pertama (`evolve-demo/`). 2 round, 7 panggilan model (5 draft + 2 summarizer).

| Panggilan | Total token | cache_read |
|---|---|---|
| draft r1d1 | 12.459 | 10.368 |
| draft r1d2 | 14.336 | 9.216 |
| summarizer round 1 | 17.372 | 13.824 |
| draft r2d1 | 17.275 | 10.368 |
| draft r2d2 | 12.670 | 9.216 |
| draft r2d3 | 13.386 | 6.912 |
| summarizer round 2 | 12.538 | 9.216 |

- Total demo: **100.036 token** (draft 70.126 + summarizer 29.910), 5/5 draft lolos check, 83 dtk.
- ~12–17 rb per panggilan. Draft one-shot (tanpa loop multi-turn) = panggilan murah; fan-out menambah jumlah panggilan, bukan ukuran prompt.

## 3. Formula biaya (unverified — extrapolasi linear)

`total ≈ rounds × (drafts + 1) × ~13 rb`

- Tuning `drafts` ±1 per round bisa menaikkan jumlah panggilan saat skor membaik.
- Estimate 3 round × 3 drafts ≈ 12 panggilan ≈ 150 rb token. Belum diukur live; ukur dengan `python3 evolve.py SPEC_DIR` lalu baca `archive.jsonl`.

## 4. vs aturan token (AGENTS.md)

1. Prompt segar < 13.000: **tercapai** — input per panggilan 1.746–6.402.
2. Non-cache tugas biasa < 35.000: **tercapai** — maksimum tercatat 17.372.
3. Cache hit > 80% sesudah panggilan pertama: **parsial** — cache_read/total 52–83%, variansi provider prefix caching. Tidak bisa diklaim konsisten.

## 5. Catatan jujur

- Variansi token provider tinggi (bandingkan benchmark fase 3: 7.963–21.467 untuk task mirip). Angka di laporan ini satu sampel per item; bukan rata-rata.
- Evolve lebih mahal dari baseline 1 panggilan (~13 rb) tapi lebih murah dari menjalankan task harness penuh per kandidat. Break-even di sekitar 3+ kandidat per round.
- Cara ukur ulang: `python3 report.py tasks/<task> --json` (task harness); baca `archive.jsonl` (evolve).