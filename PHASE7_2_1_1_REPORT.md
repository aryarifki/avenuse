# PHASE 7.2.1.1 — Tutup dua celah 7.2.1

Tanggal: 29 Des 2026. Gerbang: tes baru lulus, 62 tes lama tetap lulus (65 total OK), angka dari JSON bench.

## 1. Perubahan kode (produksi)

`run.py`:
- `STREAMING_PROBE_FILE` pindah dari `/tmp/opencode/streaming_probe.json` ke lokasi persisten di dalam harness: `/root/harness/.cache/streaming_probe.json` (`HARNESS_ROOT = Path(__file__).resolve().parent`, `.cache/` ditambahkan ke `.gitignore` sehingga tidak dikommit).
- `load_streaming_cache`: bila berkas baru belum ada, isi cache lama di `/tmp/opencode/streaming_probe.json` termigrasi ke berkas baru pada pemuatan pertama (nemotron: `streaming=false`, `token_events=0`, `rc=1`). Berkas lama tidak dihapus (baca/migrasi only, di luar /root/harness hanya ini yang disentuh).
- Akhir run: bila `status == success`, attempt > 0, dan belum pernah ada token event (`any_token_event == False`) → status **tetap success**, `state["tokens_unknown"] = True`, `stop_reason` diisi informatif ("sukses tanpa event token; token ditandai unknown"). Token tetap dikecualikan dari token/sukses; jumlahnya melalui `turns_without_token`.

`bench.py`:
- `run_harness` menangkap `tokens_unknown` dan `turns_without_token` dari state ke per-run rec.
- `aggregate`: `tokens_per_success` hanya dari run sukses **bukan** `tokens_unknown`; tambah kunci `token_unknown_success` (jumlah sukses tanpa event token) per task.
- `aggregate_all`: akumulasi `harness_token_unknown_success` / `baseline_token_unknown_success` di ringkasan; `print_result` cetak jumlahnya.
- `.gitignore`: tambah `.cache/`.

Default global opencode.json tidak diubah. Model lewat `HARNESS_MODEL`.

## 2. Hasil tes

`python3 -m unittest discover -s tests -q` → **65 OK** (58 lama dari 7.2.0 + 4 baru 7.2.1 + 3 baru 7.2.1.1):

Baru di 7.2.1.1:
- `test_streaming_probe_persistent_location_and_migration`: cache baru dibuat di `.cache` di dalam harness; isi lama (`kgw/nvidia/nemotron-3.5-super-vl:free`) termigrasi; pemuatan ulang baca dari berkas baru.
- `test_success_without_token_event_stays_success_tokens_unknown`: fake non-streaming (teks tanpa `step_finish`, tapi checks lolos) → `status=success`, `tokens_unknown=True`, `turns_without_token>=1`, `any_token_event=False`, `stop_reason` mengandung "token".
- `test_bench_excludes_token_unknown_success_from_token_per_success`: bench non-streaming sukses → `pass_at_1=1.0`, `token_unknown_success=1`, `tokens_per_success=None`, failure taxonomy `token_unknown=0`, ringkasan `harness_token_unknown_success=1`.

Bench JSON (via uji bench dengan fake opencode, `--runs 2`): `pass_at_1=1.0`, `median_tokens=42`, `mean_tokens=42`, `cache_read_ratio=0.3571` — path bench tanpa regresi; kunci baru `token_unknown_success`, `tokens_unknown`, `turns_without_token` hadir di setiap rec.

`python3 -m py_compile run.py bench.py` → OK.

## 3. Verifikasi aturan fase

- 65 tes OK; 62 tes lama tetap lulus.
- Sukses non-streaming tidak mengotori token/sukses: dikecualikan dari `tokens_per_success`, dihitung sebagai `token_unknown_success` dan disebut di laporan bench.
- Tidak ada commit berkas rahasia/cache/hasil bench mentah; `bench_results/20261229-223245.json` (asap uji manual) dibuang, tidak dikommit.

## 4. Keputusan gate

**LULUS.** Commit `266a061` (Fase 7.2.1.1) dipush ke `origin main`. Cabang main sekarang di `266a061`, bersih, sinkron dengan origin.

## 5. Catatan kejujuran

- Perubahan ini tidak naikkan turunkan pass@1 (model uji palsu deterministik; tes live model asli belum dijalankan kembali di fase ini, ada di laporan 7.2.1 sebelumnya).
- Dampak token: nol bagi skema streaming (cache probe sudah dicache per model); penambahan state kunci `tokens_unknown` tidak menambah ukuran prompt.

Fase berikutnya menurut urutan: 7.2.2 (selidiki sebab cache-read hampir nol, baru optimisasi).
