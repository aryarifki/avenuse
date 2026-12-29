# Rencana Fase 7 — Performa, Efektivitas, dan Kreativitas

Tanggal: 29 Des 2026. Status: **rencana; belum diimplementasikan.**
Fokus: hasil nyata per token/waktu, task lebih sering sukses, dan ruang eksplorasi kreatif yang terukur. Bukan security/sandbox, bukan rewrite.

## 0. Prinsip kerja

- **Ukur dulu, ubah kemudian:** setiap perubahan dibandingkan dengan baseline multi-run yang sama; satu perubahan per eksperimen.
- **Jaga perilaku lama:** 47 test lama tetap lulus; perubahan aditif/kecil di file yang sudah ada.
- **Hemat token:** patuhi aturan AGENTS.md (prompt segar <13k, non-cache <35k, cache hit >80% setelah panggilan pertama) dan beri plafon token pada benchmark/evolve.
- **Tidak ada klaim tanpa bukti:** angka di laporan harus dari `state.json`/`archive.jsonl`/output benchmark, satu sampel live ditandai sebagai satu sampel.

## 1. Gerbang 0 — Baseline yang bisa dipercaya

Masalah saat ini: `bench.py` hanya 1 run per task, membandingkan harness vs baseline. Variansi provider tinggi (7.963–21.467 token untuk task mirip), jadi satu run belum cukup untuk menilai perubahan.

Rencana:
- Tambah `eval_tasks/` berisi 4–6 task kecil yang representatif: buat file, edit/debug multi-langkah, parsing/output deterministik, hitung skor numerik (untuk evolve), dan satu task terbuka dengan `checks.sh` deterministik.
- Upgrade `bench.py` secara kompatibel:
  - `--runs N` (default 1), `--json`, simpan hasil ke `bench_results/<timestamp>.json`.
  - Ringkasan per task: pass@1, median/mean token, median wall time, cache_read ratio, dan failure taxonomy (`budget`, `stall`, `contract`, `timeout`, `rc`, `check`).
  - Mode `--compare <json>` untuk membandingkan dua hasil tanpa membaca ulang log.
- Catat baseline awal sebelum perubahan Fase 7.1–7.3.

**Gerbang lulus:** baseline tersimpan, 47 test lama tetap lulus, `bench.py --runs 1` masih kompatibel dengan pemakaian lama.

## 2. Fase 7.1 — Performa: budget di tengah turn + fail fast

### 2.1 Streaming `turn_tokens`
Masalah: `turn_tokens` baru dicek setelah turn selesai (`step_finish` terakhir), sehingga overshoot tetap dibayar penuh.

- Ubah `run_agent_turn` agar membaca stdout proses secara streaming baris per baris sambil menulis log durable.
- Hitung token dari setiap event `step_finish`; bila total turn melewati `turn_tokens`, bunuh seluruh process group saat itu juga.
- Hasil akhir tetap memakai kontrak yang sama: `status=budget`, `stop_reason=turn_token_budget_exceeded`, token parsial tercatat, `checks.sh` tidak dijalankan, log parsial tersimpan, recovery sesuai perilaku lama.
- Batas jujur: streaming hanya bisa menghentikan setelah `step_finish` yang melewati batas, bukan di tengah satu panggilan model.

### 2.2 Preflight task sebelum memanggil model
Masalah: task salah konfigurasi (mis. `checks.sh` hilang, field wajib kosong, budget bukan angka) baru ketahuan setelah token terbuang.

- Validasi ringan di awal `run.py`: field wajib, tipe budget, `checks.sh` ada, `work/` siap, konfigurasi retention valid.
- Gagal validasi = stop cepat tanpa memanggil `opencode` dan tanpa token; status/`stop_reason` jelas.
- Tidak mengubah task valid yang sudah ada.

**Gerbang lulus:** test unit streaming (di bawah batas vs melewati batas, termasuk kill cepat), test preflight (0 panggilan model), live task kecil dengan `turn_tokens` rendah terhenti lebih awal, benchmark tidak menurunkan pass rate.

## 3. Fase 7.2 — Efektivitas: retry lebih terarah dan belajar dari data

### 3.1 Informasi kegagalan yang lebih berguna di prompt
Masalah: attempt berikutnya hanya melihat `check_tail` terakhir dan state; kadang agent mengulang perbaikan yang sama (stall sudah menangkap pasif, belum mengarahkan).

- Tambah ringkasan singkat attempt sebelumnya (mis. check hash/exit terakhir dan perubahan yang belum berhasil) dengan batas ukuran ketat, disusun di bagian dinamis prompt.
- Eksperimen A/B lewat `bench.py --runs N`; jika tidak menaikkan pass@1 atau tidak menurunkan token/sukses, perubahan dibuang.

### 3.2 Prompt cache-friendly
- Susun ulang prompt: kontrak + acceptance + aturan statis di depan, state/check/recovery dinamis di belakang, agar prefiks stabil lebih mudah di-cache provider.
- Ukur cache_read ratio sebelum/sesudah; tidak mengubah isi semantik aturan.

### 3.3 Learning loop memakai bukti benchmark
- `learn.py` tetap satu parameter per trial, tetapi laporan dapat merujuk hasil benchmark/lesson yang ada.
- Tambah validasi bahwa lesson yang di-adopt tidak menurunkan metrik benchmark (opsional `--verify-bench` untuk perubahan non-budget bila diminta).
- Tetap manual untuk contract/policy/stall.

**Gerbang lulus:** benchmark multi-run menunjukkan perbaikan atau setara pada pass@1 dan token/sukses; tidak ada pelanggaran aturan token; test baru dan lama lulus.

## 4. Fase 7.3 — Kreativitas: `evolve.py` v2

Masalah saat ini: skor biner (lolos check = 1.0) membuat semua kandidat lolos seri; `chosen` memilih novelty untuk guidance tetapi tidak memisahkan kandidat terbaik secara skor/metrik; summarizer hanya melihat satu kandidat; belum ada plafon token/early stop.

Rencana:
- **Skor kontinu:** spec `evolve.json` mendukung `metric` + `direction` (`max`/`min`); exit check tetap gerbang, metrik jadi pembeda; fallback skor biner bila tidak ada metrik.
- **Pemilihan ganda:** pisahkan `chosen` (farthest-point untuk diversitas/guidance) dan `best` (skor/metrik tertinggi untuk hasil akhir). Deduplikasi hash kandidat sebelum diseleksi.
- **Guidance kaya tapi hemat:** summarizer menerima kandidat terbaik + satu kandidat paling berbeda + ringkasan dead-end (exit gagal/pesan error), dibatasi panjangnya; prefiks prompt tetap sama untuk cache.
- **Eksplorasi bertahap:** variasi prompt yang ada dirotasi; tambahkan opsi `parents` ringan (elite vs fresh) dengan batas token prompt agar tidak membludak.
- **Plafon dan early stop:** `tokens` budget total spec; berhenti bila budget habis atau tidak ada perbaikan skor selama `patience` round.
- **Tuning tetap satu angka/round:** `drafts` ±1 dipertahankan; tuning lain menyusul hanya bila data menunjukkan perlu.

**Gerbang lulus:** test fake-opencode untuk metrik/dedupe/budget/early-stop; demo live dengan metrik kontinu menunjukkan skor terbaik non-menurun dibanding versi lama pada spec yang sama, dengan total token tercatat dan dilaporkan jujur.

## 5. Fase 7.4 — Publikasi dan bukti

- Update `README` dan `PLAN.md` setelah implementasi.
- `PHASE7_REPORT.md` berisi: perubahan, test (lama + baru), hasil benchmark `--runs N` sebelum/sesudah, live evidence, angka token/waktu, dan batas jujur.
- Tetap jalankan verifikasi: `bash -n scripts/*.sh` bila ada, `python3 -m py_compile *.py tests/*.py`, `python3 -m unittest discover -s tests -q`.

## 6. Urutan eksekusi dan biaya

1. Gerbang 0: `bench.py` multi-run + `eval_tasks/` — murah, tanpa live model sampai baseline diambil.
2. Fase 7.1: streaming budget + preflight — manfaat langsung terbesar.
3. Fase 7.2: A/B prompt dan retry — hanya perubahan yang lolos benchmark.
4. Fase 7.3: `evolve.py` v2 — implementasi + test fake dulu, live demo terakhir.
5. Fase 7.4: laporan.

Perkiraan biaya live: baseline 1 run × 4–6 task, validasi 1–2 task kecil, demo evolve 1 spec; semua dijalankan dengan budget ketat dan hasil token dicatat.

## 7. Di luar cakupan

- Sandboxing/isolasi keamanan (sudah dibatalkan).
- Rewrite Rust atau latent-space/KV-cache swarm (butuh GPU/open weights).
- Workflow engine multi-layanan.
