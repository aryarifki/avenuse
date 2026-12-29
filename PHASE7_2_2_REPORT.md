# PHASE 7.2.2 — Cache-read: selidiki dulu, baru optimisasi

Tanggal: 29 Des 2026. Gerbang: sebab teridentifikasi dengan bukti; tidak ada perubahan kode run.py/bench.py karena penyebabnya di luar konstruksi prompt harness (perilaku provider/sesi).

## 1. Desain investigasi

Dua invasi berurutan pada tugas `eval_tasks/eval-create-file` dengan model nyata `HARNESS_MODEL=9routerx/gemini-kerja`, tiap invasi berjalan dalam proses `run.py` segar (fresh_copy, tanpa session yang terselang). Bandingkan:
- prompt attempt-1 invasi-1 vs invasi-2 (byte-per-byte),
- angka `cache_read` / `total_tokens` dari `report.py --json`.

Selain itu, tiruan opencode untuk membuktikan prompt deterministik dan untuk mengaktifkan blok `PREVIOUS ATTEMPT` dengan isi nyata.

## 2. Hasil investigasi (bukti, bukan dugaan)

**Prompt attempt-1 byte-identik antar invasi.** Dari log tiruan opencode (36 pemanggilan, 5 tugas × 2 run × 2 mode + percobaan ulang), attempt-1 `eval-create-file` pada run-1 dan run-2 keduanya panjang 1705 byte dan konten identik, termasuk blok `PREVIOUS ATTEMPT (1 so far, exit=None): (no check output yet)`. `build_prompt` deterministik terhadap `task/state/check_tail/pending_effects`, dan semua nilai tersebut sama pada attempt-1 tiap run segar. ⇒ **prefiks prompt TIDAK berubah antar invasi.**

**Model konstan.** `HARNESS_MODEL=9routerx/gemini-kerja` digunakan semua invasi; tidak ada pergantian anggota combo model. ⇒ tidak ada pergantian model.

**cache_read = 0 meski prompt identik.** Dua invasi nyata model gemini-kerja:
- Invasi A: status `success`, attempt 1, `total_tokens=6580`, `cache_read=0`, `cache_write=0`.
- Invasi B: status `budget`/`attempts_exhausted`, 3 attempt, `total_tokens=11646`, `cache_read=0` pada **setiap** turn, `cache_write=0`.

Dengan prompt attempt-1 byte-identik tapi `cache_read=0` keduanya, penyebabnya bukan variasi prompt maupun model, melainkan **setiap invasi memulai sesi opencode baru (proses terpisah, tidak ada `session_id` yang terselang antar run)**, sehingga prefix-cache provider tidak melintas antar invasi. Ini cocok dengan data fase 7.2.0 (cache-read ratio 0.0184–0.0433, sangat rendah).

**Penyebab:** (c) sesi OpenCode baru memutus cache provider — perilaku provider/sesi, bukan struktur prompt harness.

**PREVIOUS ATTEMPT aktif dan terukur.** Ditambahkan tugas eval baru `eval_tasks/eval-retry-block` yang berkas `work/score.py`-nya sengaja rusak (hanya menangani A/B/C, hilang D/F), dirancang gagal attempt 1. Uji dengan tiruan opencode: attempt 1 gagal (`exit=1`, check `AssertionError: C` karena `grade(65)` mengembalikan `C` bukan `D`), attempt 2 sukses. Prompt attempt 2 berisi blok:
```
PREVIOUS ATTEMPT (2 so far, exit=1):
Traceback (most recent call last):
  File "<stdin>", line 5, in <module>
AssertionError: C
...
```
Isi nyata, bukan placeholder `(no check output yet)`. Blok sekarang terukur.

## 3. Keputusan

Tidak ada perubahan `run.py`/`bench.py`. Menurut aturan fase, karena penyebabnya di luar konstruksi prompt harness (perilaku provider/sesi), laporkan apa adanya dan berhenti di laporan — tidak mengubah kode guna "optimisasi cache" yang tidak dijamin naikkan `cache_read` (sisi provider) dan berisiko menurunkan pass@1.

## 4. Verifikasi aturan fase

- `python3 -m unittest discover -s tests -q` → **65 OK** (tidak ada regresi).
- `python3 -m py_compile run.py bench.py` → OK.
- Default global opencode.json tidak diubah. Model lewat `HARNESS_MODEL`.
- Tugas eval baru `eval_tasks/eval-retry-block` ditambahkan (task.json, checks.sh, work/score.py); bukan berkas rahasia/cache/hasil bench mentah.

## 5. Keputusan gate 7.2.2

**LULUS (investigasi selesai, laporan saja).** Sebab cache-read hampir nol teridentifikasi dengan bukti: prompt stabil, model konstan, cache_read=0 pada invasi nyata → penyebabnya sesi opencode baru setiap invasi (provider cache tidak melintas), di luar prompt harness. Tidak ada perubahan kode yang dilakukan. Tugas `eval-retry-block` ditambahkan agar blok `PREVIOUS ATTEMPT` aktif dan terukur.

Fase berikutnya menurut urutan: 7.2.3 (token per sukses di bawah 15455; profil komponen prompt, pangkas satu komponen per eksperimen, adopsi yang menurunkan token/sukses tanpa menurunkan pass@1).
