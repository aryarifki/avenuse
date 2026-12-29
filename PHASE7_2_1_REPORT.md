# PHASE 7.2.1 — Model non-streaming tidak membuat harness buta

Tanggal: 29 Des 2026. Gerbang: tes baru lulus, 53 tes lama tetap lulus, satu uji live model non-streaming membuktikan status `token_unknown`.

## 1. Masalah
Kilo Gateway dan `kgw/nvidia/nemotron-3.5-super-vl:free` menghasilkan 0 event token terparse; harness mencatat 0 padahal provider mungkin memproses. Harness sebelumnya tidak membedakan "provider memproses tapi tidak stream token" dari "benar-benar 0", sehingga hasil netral-terlihat tapi sebenarnya tidak terukur.

## 2. Perubahan kode (produksi)

`run.py`:
- `parse_stream` sekarang mengembalikan `(text, session, tokens, step_finish_count)`: hitung event `step_finish` terparse per turn.
- Preflight `probe_streaming(model)`: probe kemampuan streaming sekali per model, hasil dicache di `/tmp/opencode/streaming_probe.json`, tidak di-probe ulang tiap run. Gagal probe default ke `streaming=True` agar satu probe gagal tidak memblokir run.
- State tambah `model`, `model_streaming`, `turns_without_token`, `any_token_event`.
- Setiap turn: jika ada `step_finish` → `any_token_event=True`; jika tidak → `turns_without_token`++.
- Akhir run: jika status != success, attempt > 0, dan belum pernah ada token event → status `token_unknown` (bukan 0 / budget), catat stop, dikecualikan dari token/sukses, jumlahnya disebut via `turns_without_token`.

`bench.py`:
- `token_unknown` masuk daftar `FAILURE_TYPES`.
- `tokens_per_success` = None jika tidak ada run sukses (jadi `token_unknown` tidak dihitung di rata-rata token/sukses).

## 3. Hasil tes

`python3 -m unittest discover -s tests -q` → **62 tes OK** (58 lama + 4 baru `tests/test_phase7_2_1.py`):
- `test_non_streaming_turn_is_token_unknown`: model palsu tanpa `step_finish` → `status=token_unknown`, `stop_reason` mengandung "token", `turns_without_token≥1`, `any_token_event=False`, tokens nol, event `stop` bertipe `token_unknown` ada di events.
- `test_streaming_probe_cached_once_per_model`: model yang sama di-probe sekali saja (counter=1), hasil cache.
- `test_streaming_probe_non_streaming_returns_false`: model tanpa token event → probe false, `token_events=0` di cache.
- `test_token_unknown_excluded_from_token_per_success_in_bench`: bench run non-streaming → `pass_at_1=0.0`, taksonomi `token_unknown=1`, `tokens_per_success=None`.

## 4. Uji live model non-streaming
Model `kgw/nvidia/nemotron-3.5-super-vl:free` (model yang sebelumnya 0 token event pada fase 7.2), `eval-create-file`, `HARNESS_MODEL` diset, cache probe dihapus sebelum mulai.

`state.json` akhir:
- `status`: `token_unknown`
- `stop_reason`: `no parseable token event in any turn`
- `attempt`: 3
- `model`: `kgw/nvidia/nemotron-3.5-super-vl:free`
- `model_streaming`: `false`
- `turns_without_token`: 3
- `any_token_event`: `false`
- `tokens`: semua nol

Bukti terpenuhi: satu uji live model non-streaming membuktikan status `token_unknown`, bukan 0, dan jumlah turn disebut (3).

Probe cache konfirmasi (`/tmp/opencode/streaming_probe.json`): nemotron `streaming=false`, `token_events=0`, `rc=1`.

## 5. Verifikasi aturan fase
- `python3 -m unittest discover -s tests -q` → 62 tes OK.
- `python3 -m py_compile run.py bench.py evolve.py` → OK.
- Default global opencode.json tidak diubah. Model lewat `HARNESS_MODEL`.
- Tidak ada publish; folder di luar /root/harness tidak disentuh (cache probe di /tmp/opencode, izin baca).

## 6. Keputusan gate 7.2.1
**LULUS.** Tes baru lulus, 53 tes lama tetap lulus (total 62), uji live nemotron → `token_unknown` dengan jumlah turn disebut dan tokens nol, dikecualikan dari token/sukses.

Fase berikutnya: 7.2.2 (cache-read ratio 0.35 → 0.8): ukur bagian prompt yang berubah tiap attempt, susun ulang agar prefiks stabil, A/B sebelum vs sesudah. Mulai?
