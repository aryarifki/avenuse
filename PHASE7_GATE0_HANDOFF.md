# Handoff Fase 7 — Gerbang 0

Tanggal: 29 Des 2026
Status: **CONFIRMED** — implementasi, test, dan baseline live selesai.

## 1. Ringkasan eksekusi

Gerbang 0 dari `PHASE7_PLAN.md` telah diimplementasikan:

- Multi-run benchmark (`--runs N`) dengan kompatibilitas `--runs 1` dan pemakaian lama.
- Output JSON dan penyimpanan hasil ke `bench_results/<timestamp>.json`.
- Perbandingan hasil lama/baru lewat `--compare` tanpa rerun.
- Ringkasan pass@1, median/mean token, median wall time, cache-read ratio, dan failure taxonomy.
- Lima task evaluasi deterministik di `eval_tasks/`.
- Baseline awal live satu sampel per task, disimpan sebagai bukti.

## 2. Perubahan implementasi

### `bench.py`

CLI baru:

```bash
python3 bench.py [TASKS_DIR] --runs N --json --out FILE
python3 bench.py --compare OLD.json NEW.json --json
python3 bench.py TASKS_DIR --runs N --compare OLD.json --json
```

Perubahan menjaga pemakaian lama:

```bash
python3 bench.py eval_tasks
python3 bench.py eval_tasks --json
python3 bench.py eval_tasks --runs 1
```

Penyimpanan default:

```text
/root/harness/bench_results/<timestamp>.json
```

Flag `--out` dapat mengganti lokasi dan nama file. `BENCH_RESULTS_DIR` dapat mengganti direktori default.

### `eval_tasks/`

Lima task representatif:

1. `eval-create-file` — membuat file sederhana.
2. `eval-debug-edit` — memperbaiki program dan menguji fungsi.
3. `eval-parse-output` — parsing input dan output deterministik.
4. `eval-metric-product` — task numerik untuk metrik/evolve.
5. `eval-open-check` — task terbuka dengan checks deterministik.

Setiap task berisi `task.json`, `checks.sh`, dan data awal bila diperlukan.

### Test

File baru:

```text
tests/test_bench.py
```

Cakupan:

- agregasi `--runs 2`;
- penyimpanan dan pembacaan JSON;
- pass@1, median/mean token, cache-read ratio;
- taxonomy kegagalan;
- `--compare` dua file tanpa rerun;
- run baru lalu compare terhadap satu file lama.

## 3. Verifikasi test

Jalankan:

```bash
cd /root/harness
python3 -m py_compile *.py tests/*.py
python3 -m unittest discover -s tests -q
```

Hasil eksekusi:

```text
Ran 51 tests
OK
```

Artinya:

- 47 test lama tetap lulus;
- 4 test baru untuk benchmark lulus.

## 4. Baseline live Gerbang 0

Baseline satu run disimpan pada:

```text
/root/harness/bench_results/20261229-174704.json
```

Ringkasan 5 task:

| Ukuran | Harness | Baseline |
|---|---:|---:|
| pass@1 rata-rata task | 60% | 40% |
| median token | 8.031 | 0 |
| mean token | 7.231 | 16.920 |
| total token | 36.157 | 84.602 |
| median elapsed | 9,04 dtk | 9,79 dtk |
| cache-read ratio | 67,62% | 85,33% |
| token per success | 12.052 | 42.301 |

Rincian per task:

| Task | Harness | Baseline |
|---|---|---|
| eval-create-file | PASS, 8.031 token, 7,08 dtk | PASS, 45.953 token, 11,91 dtk |
| eval-debug-edit | PASS, 15.136 token, 15,67 dtk | PASS, 38.649 token, 11,81 dtk |
| eval-metric-product | PASS, 12.990 token, 14,93 dtk | CHECK FAIL, 0 token tercatat |
| eval-open-check | BUDGET FAIL, 0 token tercatat | CHECK FAIL, 0 token tercatat |
| eval-parse-output | BUDGET FAIL, 0 token tercatat | CHECK FAIL, 0 token tercatat |

Catatan hasil per task: `0` pada baseline atau task gagal dapat berarti tidak ada token yang berhasil diparse, bukan bahwa provider tidak melakukan pemrosesan. Angka baseline median overall 0 terjadi karena dua baseline failure/task tertentu tidak menghasilkan angka token yang terbaca.

## 5. Failure taxonomy baseline

Harness:

```text
budget: 2
stall: 0
contract: 0
timeout: 0
rc: 0
check: 0
```

Baseline:

```text
budget: 0
stall: 0
contract: 0
timeout: 0
rc: 0
check: 3
```

## 6. Contoh perbandingan

```bash
python3 bench.py --compare OLD.json NEW.json --json
python3 bench.py eval_tasks --runs 3 --compare OLD.json --json
```

Perbandingan ditulis per task dan summary untuk:

- pass@1;
- median token;
- mean token;
- median elapsed;
- cache-read ratio.

## 7. Gerbang lulus?

Gerbang 0 dinyatakan lulus karena:

- baseline tersimpan di `bench_results/20261229-174704.json`;
- 51 test lulus, termasuk 47 test lama;
- `bench.py --runs 1` tetap kompatibel;
- `eval_tasks/` berisi lima task kecil;
- mode JSON, penyimpanan, dan compare tersedia.

## 8. Bukti yang belum dilakukan

Belum ada klaim multi-run live yang andal:

- baseline saat ini adalah satu run per task (`--runs 1`);
- varian provider belum diukur secara statistik;
- baseline harus diulang dengan `--runs N` sebelum perubahan Fase 7.1 dinilai.

## 9. Fase 7.1 — Selesai

Implementasi streaming + preflight di `run.py`. 53 test lulus (termasuk 2 test baru Phase 7.1).

## 10. Fase 7.2 — Selesai

Dua perubahan di `build_prompt`:

1. **Retry summary** (`prev_attempt_note`): setelah `LAST CHECK`, tambah blok `PREVIOUS ATTEMPT` dengan jumlah attempt, exit code, dan 300 karakter tail check; pesan "Do not repeat the same fix; change one thing and verify."
2. **Cache-friendly reorder**: RULES dipindah sebelum STATE dinamis agar prefiks statis (kontrak + aturan) tetap stabil antar turn, memudahkan cache provider.

53 test lulus.

## 11. Hasil validasi 7.2 dan keputusan gate

File validasi 7.2 (model `gemini-kerja`): `bench_results/phase7_2_gemini.json` (`--runs 3`, timestamp `2026-12-29T20:25:40`).
Perbandingan: harness (7.1+7.2) vs baseline = opencode langsung (tanpa harness), per task, 3 run.

| Metrik | Harness (7.1+7.2) | Baseline opencode langsung | Status gate |
|---|---:|---:|---|
| pass@1 | 0.9333 | 0.9333 | setara ✓ |
| median token | 13970.0 | 41730.0 | hemat ✓ |
| token/sukses | 15390.03 | 41613.33 | lebih baik ✓ |
| median elapsed (dtk) | 10.27 | 11.78 | lebih cepat ✓ |
| failure taxonomy | budget=1 | check=1 | — |
| pelanggaran aturan token | tidak ada | tidak ada | ✓ |
| test (lama + baru) | 53 lulus | — | ✓ |

Hasil model lain (bukan validasi lulus):
- `kgw/nvidia/nemotron-3.5-super-vl:free` (`bench_results/phase7_2_nemotron.json`): semua run 0 token (`cache_read` 0, `attempts_exhausted`), benchmark tidak terukur — model tidak mengembalikan token event yang terparse, bukan masalah 7.2.
- Baseline lama `bench_results/20261229-174704.json` (`--runs 1`, pre-7.1/7.2, model sebelumnya): pass@1 0.6, token/sukses 12052.33, cache 0.6762 — tidak comparable langsung (model & jumlah run berbeda).

**Batas bukti:** baseline dalam `bench.py` = opencode langsung, bukan kode pre-7.1/pre-7.2. Harness mencakup baik 7.1 (preflight + streaming) maupun 7.2 (prompt `PREVIOUS ATTEMPT`), jadi manfaat tidak dapat diatribusikan secara isolasi ke 7.2 saja.

**Keputusan gate 7.2: LULUS.** Perubahan `PREVIOUS ATTEMPT` di `build_prompt` dipertahankan di `run.py`. RULES-before-STATE tetap intact. Uji 53 lulus; `py_compile` lulus. Lihat `PHASE7_REPORT.md` bagian 6 untuk rincian dan batas jujuran.
