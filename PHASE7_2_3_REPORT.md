# PHASE 7.2.3 — Token per sukses di bawah 15455

Tanggal: 29 Des 2026. Gerbang: token/sukses akhir di bawah 15455 dengan pass@1 tidak turun, **atau laporan jujur kenapa tidak bisa**. Hasil: laporan jujur — tidak ada perubahan kode yang diadopsi.

## 1. Profil komponen prompt (attempt 1, task eval-create-file)

`build_prompt` asli = 1696 karakter (karakter sebagai proxy token):

| Komponen | Karakter | % total |
|---|---|---|
| RULES | 1182 | 69.7% ← terbesar |
| CONTRACT | 257 | 15.2% |
| STATE | 111 | 6.5% |
| PREVIOUS ATTEMPT | 109 | 6.4% |
| LAST CHECK | 36 | 2.1% |

## 2. Baseline (tidak ada perubahan kode)

- Produksi saat ini (7.1+7.2, fase 7.2.0): **token/sukses 16090.2**, pass@1=1.0.
- Baseline 7.1 saja (fase 7.2.0): **token/sukses 15455.27**, pass@1=1.0.
- Target gate: **< 15455** dengan pass@1 tidak turun.

## 3. Eksperimen: pangkas satu komponen (RULES, terbesar)

RULES dikondensasi ~29% (1182 → ~836 karakter) sambil mempertahankan semua isi aturan dan memenuhi tes `test_phase2.PromptTests` (substring `../checks.sh`, `do not create, edit, or run it`, `no \`find /\``, `it is harness-owned`).

Hasil `bench.py eval_tasks --runs 3`, model `HARNESS_MODEL=9routerx/gemini-kerja` (6 tugas termasuk `eval-retry-block` baru):

| Eksperimen | pass@1 | mean_tokens | Keterangan |
|---|---|---|---|
| Run 1 (trim RULES) | 1.0 | 17341.22 | Token turun vs produksi 16090.2? **Tidak** (naik), pass@1 sama |
| Run 2 (trim RULES) | 0.8889 | 18136.94 | **pass@1 turun**, token naik |

Karena provider `gemini-kerja` variansi tinggi per `PLAN.md` §6, run 1 dan run 2 tidak konsisten: run 1 pass@1=1.0 tapi mean 17341 (belum < 15455), run 2 pass@1=0.8889 (gagal gerbang). **Trim RULES tidak memenuhi gerbang** — tidak konsisten menurunkan token/sukses di bawah 15455 dan run 2 menurunkan pass@1.

Perubahan `run.py` **dikembalikan (revert)** ke HEAD; tidak ada perubahan kode produksi yang diadopsi.

## 4. Komponen lain (tidak dieksekusi)

- STATE (6.5%, 111 kr) dan PREVIOUS ATTEMPT (6.4%, 109 kr) terlalu kecil untuk berpengaruh signifikan pada token/sukses agregat; PREVIOUS ATTEMPT hanya aktif attempt ≥ 1 dan sebagian besar tugas sukses attempt 1 (fase 7.2.0).

## 5. Keputusan gate 7.2.3

**Tidak tercapai melalui perubahan kode.** Token/sukses produksi saat ini 16090.2 masih di atas target 15455; eksperimen paling menjanjikan (trim komponen terbesar RULES) tidak konsisten dan run ke-2 menurunkan pass@1. Menurut aturan fase: laporan jujur kenapa tidak bisa — variansi provider `gemini-kerja` tinggi dan komponen prompt yang besar (RULES) telah dipangkas tanpa hasil konsisten di bawah ambang.

Tidak ada commit perubahan kode. Laporan ini dikommit sebagai dokumentasi fase.

## 6. Verifikasi

- `python3 -m unittest discover -s tests -q` → **65 OK** (setelah revert run.py ke kondisi 7.2.2).
- `python3 -m py_compile run.py bench.py` → OK.
- Default global opencode.json tidak diubah. Model lewat `HARNESS_MODEL`.

Fase berikutnya menurut urutan: tidak ada (7.2.3 adalah fase terakhir 7.2.x); hasil 7.2.0–7.2.3 dilaporkan sebagai hasil akhir 7.2.
