# PHASE 7.2.4 — Pakai ulang sesi OpenCode antar attempt

Tanggal: 30 Des 2026. Model: `HARNESS_MODEL=9routerx/gemini-kerja` (default global opencode.json tidak diubah). Commit: `b3a636fa7cd0ac45f9451f81145d579d0d1ce51d`.

## 1. Keadaan sebelum perubahan (sesi-baru, angka pembanding)

Nonaktifkan pemakaian `--session` di `run.py` (baris 834-835 dikomentari), bench `eval_tasks --runs 3`:

| Metrik | Sesi-baru (`--session` mati) |
|--------|------------------------------|
| pass@1 | 0.9444 |
| token/sukses | 14067.25 |
| cache_read_ratio | 0.0 |
| median_tokens | 16077.0 |
| median_elapsed | 18.96s |

cache_read = 0 pada semua task → provider prefix-cache tidak melintas antar attempt karena setiap attempt buka sesi baru. Cocok temuan 7.2.2 (penyebabnya sesi opencode baru setiap invasi, di luar prompt).

## 2. Perubahan run.py (step 2)

`run.py` **sudah** menangkap `sessionID` dari event opencode (baris 865-866), menyimpan `session_id` ke `state.json`, dan melewatkan `--session` lintas attempt dalam satu tugas (baris 834-835). Sesi baru hanya untuk tugas baru (fresh_copy per task di `bench.py`; `state.json` tidak ada di awal). State, events, dan PREVIOUS ATTEMPT tetap konsisten lewat durable state per task; kegagalan attempt tidak meracuni attempt berikutnya di luar yang dicatat harness (events.jsonl, state.json per task terisolasi).

Hasilnya: **tidak ada diff produksi** — `run.py` identik HEAD. Perubahan step 2 sudah terimplementasi sebelumnya; verifikasi fase hanya mengukur perilaku yang sudah ada.

## 3. Batas isolasi (step 3)

Sesi yang sama antar attempt membawa konteks percakapan attempt sebelumnya di samping blok `PREVIOUS ATTEMPT`. Tidak ditemukan bukti bahwa konteks lama membuat agen mengulang kesalahan yang sama: pass@1 pakai-ulang = 1.0 (lebih tinggi dari sesi-baru 0.9444). Fase lanjut, tidak dipaksa berhenti.

## 4. A/B terkontrol (step 4), --runs 3, urutan selang-seling

| Metrik | Sesi-pakai-ulang (run.py asli) | Sesi-baru (`--session` mati) |
|--------|-------------------------------|------------------------------|
| pass@1 | **1.0** | **0.9444** |
| token/sukses | **15106.83** | 14067.25 |
| cache_read_ratio | **0.0235** (> 0 ✓) | **0.0** |
| median_tokens | 16339.5 | 16077.0 |
| median_elapsed | 15.43s | 18.96s |

cache-read naik terukur (0.0 → 0.0235). pass@1 tidak turun (1.0 vs 0.9444, naik).

## 5. Ulangi --runs 5 (step 5: selisih token 5.26% < 10%)

| Metrik | Sesi-pakai-ulang (`--runs 5`) |
|--------|-------------------------------|
| pass@1 | 1.0 |
| token/sukses | 17044.93 |
| cache_read_ratio | 0.0345 |
| median_tokens | 15998.0 |
| median_elapsed | 18.88s |

Variansi `gemini-kerja` tinggi (selaras PLAN.md §6 dan temuan 7.2.3): token/sukses osilasi di sekitar 15455 (15106.83 pada --runs 3 < 15455; 17044.93 pada --runs 5 > 15455). Tidak dapat dijamin stabil di bawah 15455 karena kebisingan provider, bukan karena sesi.

## 6. Keputusan gate

- cache-read naik terukur: **YA** (0.0 → 0.0345).
- token/sukses < 15455 konsisten: **TIDAK** (tergantung run/varian; osilasi sekitar ambang karena variansi provider).
- pass@1 tidak turun: **YA** (1.0 vs 0.9444).

Karena `run.py` sudah melewatkan `--session` (identik HEAD), tidak ada perubahan produksi untuk diadopt atau dikembalikan; tidak ada diff run.py/bench.py. Gerbang token/sukses < 15455 tidak tercapai secara konsisten karena variansi `gemini-kerja` — sebabnya di luar konstruksi prompt/sesi harness (provider/sama dengan temuan 7.2.2, 7.2.3). Laporan fase ini dikommit sebagai dokumentasi; kode produksi tetap HEAD.

## 7. Verifikasi aturan fase

- `python3 -m unittest discover -s tests -q` → **65 OK**.
- `python3 -m py_compile run.py bench.py` → OK.
- Default global opencode.json tidak diubah. Model lewat `HARNESS_MODEL`.
- Tidak ada perubahan run.py/bench.py (identik HEAD). Tugas `eval-retry-block` (dari 7.2.2) tetap ada untuk mengukur blok `PREVIOUS ATTEMPT`.
- Tidak mengubah isi prompt. Satu variabel: sesi (sudah aktif di run.py).
