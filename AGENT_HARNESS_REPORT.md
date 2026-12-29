# Laporan Pemasangan Agen `@harness` di OpenCode

Tanggal: 30 Des 2026. Status: **terpasang dan teruji end-to-end**.

## 1. Berkas agen

- Definisi: `/root/harness/agents/harness.md` (di dalam repo, ikut dikomit).
- Symlink config OpenCode: `/root/.config/opencode/agents/harness.md` -> `/root/harness/agents/harness.md`. Config pribadi (`/root/.config/opencode/opencode.json`) tidak diubah dan tidak dikomit.
- Terdaftar: `opencode debug agents` → id `harness`, mode `primary`. Agen lain (`build`, `plan`, `min`, `explore`, `general`, `compaction`, `summary`, `title`) tidak berubah.

## 2. Bentuk agen (pembungkus, bukan pekerja)

- System prompt 12 baris: kontrak -> approval -> `python3 run.py tasks/<id>` -> laporan. Tanpa skill, tanpa subagent, tanpa web.
- Tool: `*` deny; allow hanya read/edit/shell/glob/grep (cukup untuk tulis `task.json` + `checks.sh` dan jalankan `run.py`).
- Pekerja di dalam harness tetap `agent: min` (`.config`/symlink `min.md` tidak disentuh). `run.py` tetap yang memegang `checks.sh` (hash snapshot `CONTRACT_FILES`), jadi agen pekerja tidak bisa mengeditnya.

## 3. Token prompt segar (gerbang < 10000)

| Pengukuran | input token panggilan pertama |
|---|---|
| Probe `agent: min`, prompt "Reply with exactly: ok" | 3.708 |
| Probe `agent: harness` (sesudah pemasangan), prompt sama | **3.843** |

Selisih +135 token (definisi agen). LULUS (< 10000).

## 4. Uji end-to-end lewat mention `@harness`

Sesi baru: `opencode run --standalone --agent harness` di `/root/harness`, model `9routerx/nousai/nous/deepseek-v4.1-flash-1214-free`.

- Agen menyusun `tasks/e2e-harness/task.json` (objective, constraints, acceptance, budget attempts 4/tokens 40000/stall 2/minutes 10, delivery `work/hasil.txt`) dan `tasks/e2e-harness/checks.sh` (cek `hasil.txt` berisi `halo-harness`).
- `python3 run.py tasks/e2e-harness` → `{"attempt": 1, "exit": 0, "status": "success", "tokens": 8519}`.
- Vonis checks kembali ke sesi: `status success`, `check_exit 0`, `turns_without_token 0` (tidak ada `token_unknown`), `stop_reason null`.
- Delivery: `tasks/e2e-harness/work/hasil.txt` = `halo-harness`.

| Metrik | Nilai |
|---|---|
| Token prompt segar agen `@harness` | 3.843 input |
| Token total sesi uji (pembungkus + harness `min`) | **65.985** (input 64.940, output 1.045, cache 0) |
| Token di dalam harness (`min`) | 8.519 |
| Biaya wrapper (selisih) | ~57.466 |

Catatan jujur: wrapper memakai ~7x token harness sendiri karena agent membuka `run.py` penuh (72 KB) dan mengulang verifikasi. Rate limit free 8 req/menit sempat memicu 3 retry; tidak mengubah hasil.

## 5. Verifikasi

- `python3 -m unittest discover -s tests -q` di `/root/harness` → `Ran 65 tests ... OK`.
- Default global `opencode.json` tidak diubah. Model lewat `HARNESS_MODEL` / `--model`.
- Tidak ada publish, tidak ada commit proyek pemilik, tidak menyentuh folder di luar tugas.
