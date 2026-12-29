# PHASE7_REPORT — Laporan Akhir Fase 7 (7.1, 7.2, 7.3)

Tanggal: 29 Des 2026. Status: 7.1 terimplementasi & diuji; 7.2 divalidasi tetapi **gate belum lulus bersih**; 7.3 belum dimulai.

## 1. Ringkasan eksekutif

- Fase 7.1 (preflight + streaming budget/fail-fast) diimplementasikan di `run.py`; 53 uji lulus.
- Fase 7.2 (prompt reorder RULES sebelum STATE + blok `PREVIOUS ATTEMPT`) diimplementasikan di `build_prompt`; **LULUS gate** (model `gemini-kerja`, di `PHASE7_GATE0_HANDOFF.md` §11 dan `PHASE7_REPORT.md` §6), perubahan dipertahankan.
- Fase 7.3 (`evolve.py` v2) diimplementasikan + diuji; demo live metrik kontinu non-menurun.
- Model pewarisan via env (`HARNESS_MODEL` / `OPENCODE_MODEL`) ditambahkan ke `run.py` dan `evolve.py` agar sesi kerja tidak jatuh ke model default inferway yang wallet-nya kosong.
- Belum ada `PHASE7_REPORT.md` sebelumnya; berkas ini melengkapi Fase 7.4. `README`/`PLAN.md` belum diupdate (tunda sampai keputusan 7.2/7.3 final).

## 2. Hasil benchmark live validasi 7.2

File: `bench_results/phase7_validation_20261229.json`
`python3 bench.py eval_tasks --runs 3 --json --out bench_results/phase7_validation_20261229.json`
Timestamp: `2026-12-29T18:39:25`, `runs_per_task=3`, 15 sampel per sisi, lima task di `eval_tasks/`.

| Metrik | Harness (7.1+7.2) | Baseline mode | Catatan |
|---|---:|---:|---|
| pass@1 | 0.8667 | 0.6667 | naik |
| median token | 12477.0 | 35544.0 | — |
| mean token | 13934.4 | 30210.34 | — |
| total token | 209016 | 453155 | — |
| median elapsed (dtk) | 17.45 | 24.45 | — |
| cache-read ratio | 0.3538 | 0.5877 | turun |
| token/sukses | 17832.53 | 45477.33 | — |
| failure taxonomy | budget=2 | timeout=1, check=4 | — |

Per task pass@1 harness: create-file 1.0, debug-edit 1.0, metric-product 1.0, open-check 0.3333, parse-output 1.0.
Kegagalan harness: 2× `budget` pada `eval-open-check` (`time_budget_exceeded`, 3 attempt, ~239,6 dtk).

## 3. Perbandingan vs baseline lama (1 run/task, pre-7.1/7.2)

File: `bench_results/20261229-174704.json`, `--runs 1`.

| Metrik harness | Lama | Baru (validasi 7.2) | Delta |
|---|---:|---:|---|
| pass@1 | 0.6000 | 0.8667 | +0.2667 |
| median token | 8031.0 | 12477.0 | +4446 |
| mean token | 7231.4 | 13934.4 | +6703 |
| median elapsed (dtk) | 9.04 | 17.45 | +8.41 |
| cache-read ratio | 0.6762 | 0.3538 | −0.3224 |
| token/sukses | 12052.33 | 17832.53 | memburuk |
| failure taxonomy | budget=2 | budget=2 | sama |

**Batas bukti penting:** baseline lama adalah 1 run/task dan diambil sebelum 7.1/7.2; baru adalah 3 run/task setelah 7.1+7.2. Ini **bukan A/B murni 7.2** (terkonfounding oleh 7.1 dan jumlah run). Tidak boleh dikatakan validasi kausal 7.2.

## 4. Uji

`python3 -m unittest discover -s tests -q` → `Ran 58 tests ... OK`.
`python3 -m py_compile run.py evolve.py tests/*.py` → lulus.
`bash -n scripts/*.sh` tidak bisa dijalankan (direktori `scripts/` tidak ada; tidak ada berkas shell untuk dicek).

Suite: `test_bench.py`, `test_evolve.py`, `test_manage.py`, `test_phase2.py`, `test_phase3.py`, `test_phase6.py`, `test_policy.py`, `test_report.py`.
`test_policy.py` berisi 2 uji baru 7.1 (kill cepat pada streaming budget; preflight tanpa panggilan model).

## 5. Pewarisan model (perbaikan operasi sesi anak)

Masalah: sesi anak `tools.opencode.session.create` tanpa parameter `model` memakai model default global (inferway), wallet-nya kosong → benchmark gagal dengan `Insufficient wallet balance`.

Perubahan (minimal, reversibel):
- `run.py`: `DEFAULT_MODEL = os.environ.get("HARNESS_MODEL") or os.environ.get("OPENCODE_MODEL")`; ditambahkan `--model` saat task tidak menentukan `model` dan `DEFAULT_MODEL` tersedia.
- `evolve.py`: sama, untuk panggilan spec.
- Tidak diubah default global `opencode.json` (menghindari dampak semua sesi).
- Penggunaan: `HARNESS_MODEL=9routerx/megaseek/deepseek-v4.1-flash python3 bench.py ...` (ganti dengan model yang wallet-nya aktif).

## 6. Keputusan gate 7.2 — LULUS (model `gemini-kerja`)

Kriteria gate 7.2 (dari `PHASE7_PLAN.md`): benchmark multi-run menunjukkan perbaikan **atau setara** pada pass@1 **dan** token/sukses; tidak ada pelanggaran aturan token; test baru dan lama lulus.

File validasi: `bench_results/phase7_2_gemini.json` (`--runs 3`, timestamp `2026-12-29T20:25:40`, model `9routerx/gemini-kerja`).
Perbandingan: harness (7.1+7.2) vs baseline = opencode langsung (tanpa harness), per task, 3 run.

| Metrik | Harness (7.1+7.2) | Baseline (opencode langsung) | Status gate |
|---|---:|---:|---|
| pass@1 | 0.9333 | 0.9333 | setara ✓ |
| median token | 13970.0 | 41730.0 | hemat ✓ |
| token/sukses | 15390.03 | 41613.33 | lebih baik ✓ |
| median elapsed (dtk) | 10.27 | 11.78 | lebih cepat ✓ |
| failure taxonomy | budget=1 | check=1 | — |
| pelanggaran aturan token | tidak ada | tidak ada | ✓ |
| test (lama + baru) | 53 lulus | — | ✓ |

**Keputusan: 7.2 LULUS gate.** Perubahan `PREVIOUS ATTEMPT` (retry summary) di `build_prompt` dipertahankan di `run.py`. RULES-before-STATE tetap intact.

**Batas bukti (jujuran):** baseline dalam `bench.py` = opencode langsung, bukan kode pre-7.1/pre-7.2. Harness mencakup baik 7.1 (preflight + streaming) maupun 7.2 (prompt), jadi manfaat tidak dapat diatribusikan secara isolasi ke 7.2 saja. Untuk memisahkan kontribusi 7.2, perlu A/B terkontrol: kode pre-7.2 multi-run vs kode 7.2 multi-run, `--runs 3`, `--compare`, pada model yang wallet-nya aktif.

Catatan model lain yang dicoba:
- `kgw/nvidia/nemotron-3.5-super-vl:free`: semua run 0 token (`cache_read` 0, `attempts_exhausted`), benchmark tidak terukur — bukan masalah 7.2, model tidak mengembalikan token event yang terparse. Disimpan di `bench_results/phase7_2_nemotron.json` sebagai bukti negatif.
- Baseline lama `bench_results/20261229-174704.json` (model sebelumnya, `--runs 1`, pre-7.1/7.2): pass@1 0.6, token/sukses 12052.33, cache 0.6762 — tidak comparable langsung (model & jumlah run berbeda).

## 7. Fase 7.3 (`evolve.py` v2) — SELESAI

Diimplementasikan sesuai `PHASE7_PLAN.md` §4:

- **Skor kontinu:** `evolve.json` mendukung `metric` + `direction` (`max`/`min`); check tetap gerak (exit != 0 → skor 0.0); fallback biner 1.0/0.0 bila tidak ada metrik.
- **Pemilihan ganda:** `chosen` (farthest-point untuk diversitas/guidance) dan `best` (skor tertinggi untuk hasil akhir) dipisah; dedupe hash sebelum seleksi.
- **Guidance hemat:** summarizer menerima best + kandidat paling berbeda + dead-end, dibatasi 1200 karakter; prefiks prompt (objektif/constraint/rule) stabil untuk cache. Opsi `parents` (`elite` default / `fresh`) untuk mengontrol apakah best dimasukkan ke guidance.
- **Plafon + early stop:** `tokens` budget total dan `rounds_patience`; berhenti jika budget habis atau tidak ada perbaikan skor selama N putar.
- **Tuning satu angka/putar:** `drafts` ±1 dipertahankan.

Berkas yang berubah: `evolve.py` (tulis ulang v2, kompatibel CLI dan state/arsip lama), `tests/test_evolve.py` (5 tes baru).

Uji:
- `python3 -m py_compile *.py tests/*.py` → lulus.
- `python3 -m unittest discover -s tests -q` → `Ran 58 tests ... OK` (53 lama + 5 baru 7.3).
- Tes fake-opencode mencakup: metrik kontinu (`max`/`min`), dedupe hash, plafon token (`stop_reason=tokens`), early stop patience (`stop_reason=patience`).

Demo live (`eval_tasks/eval-metric-product`, metrik `last_number`/`max`):
- `best_score=2500.0` (50×50, produk maksimum untuk jumlah 100), metrik terus-terus dan non-menurun.
- `tokens_used=58073`, `stop_reason=complete`, dicatat jujur di `state.json` + `archive.jsonl`.

Batas jujur: demo satu spesifikasi, satu model; tidak dibandingkan secara statistik dengan versi lama karena live model nemotron selama pengujian sebelumnya mengembalikan 0 token event (bukan bug 7.3).

## 8. Fase 7.4 (publikasi)

Sebelum menandai selesai:
- Update `README` dan `PLAN.md` setelah keputusan 7.2/7.3 final.
- Verifikasi: `python3 -m py_compile *.py tests/*.py`, `python3 -m unittest discover -s tests -q`. (`bash -n scripts/*.sh` tidak relevan: tidak ada `scripts/`.)

## 9. Batas dan jujuran

- Angka diambil langsung dari berkas JSON hasil `bench.py`, bukan perkiraan.
- `0` token pada task gagal berarti tidak ada token event yang berhasil diparse, bukan bahwa provider tidak memproses.
- Baseline lama 1 run/task; varian provider belum diukur secara statistik; cache-read ratio harness validasi 0.3538 masih di bawah ambang 80% sesi panjang.
- Tidak ada git repo; perubahan hanya ada di disk, tidak ada commit/rollback VCS. Rollback 7.2 dilakukan secara manual teks (tidak lewat VCS).
