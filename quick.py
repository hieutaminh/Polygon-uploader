"""Select finished JSON problems and let Polygon do the rest."""
import queue
import sys
import threading
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import account
import bank
from polygon_upload import Polygon, load_problem, upload, watch


def publish_batch(paths, api, report, save_bank=True):
    """Start all builds before waiting for them. Report a separate result per input."""
    pending = []
    results = []
    seen = set()
    for path in paths:
        path = Path(path)
        title = path.name
        remote_id = None
        def target(pid):
            nonlocal remote_id
            remote_id = pid
            if save_bank:
                try:
                    bank.put(path)
                    bank.bind(problem["name"], pid)
                except Exception as exc:
                    report(f"Không lưu được ID cục bộ: {exc}")
        try:
            problem = load_problem(path)
            title = problem["name"]
            if title in seen:
                raise ValueError("Trùng tên bài trong đợt upload.")
            seen.add(title)
            report(f"⏳ {title} · {len(problem['tests'])} test thủ công")
            upload(api, problem, build=True, log=report, on_target=target,
                   on_package=lambda pid, pkg, before, rev: pending.append(
                       (title, pid, pkg, before, rev)))
            report(f"Đã gửi yêu cầu build · ID {remote_id}")
        except Exception as exc:
            detail = f"{title}: {exc}"
            if remote_id:
                detail += f" (Polygon ID {remote_id})"
            results.append((title, "LỖI", remote_id))
            report("❌ " + detail)

    for title, pid, pkg, before, rev in pending:
        try:
            verified = watch(api, pid, pkg, log=report, before=before, revision=rev)
            status = "READY + VERIFIED" if verified else "READY (chưa có kết quả verification)"
            results.append((title, status, pid))
            report(f"✓ {title} · {status} · ID {pid}")
        except Exception as exc:
            results.append((title, "CẦN KIỂM TRA BUILD", pid))
            report(f"⚠ {title} · ID {pid}: {exc}")
    return results


class Quick:
    def __init__(self, root):
        self.root = root
        self.busy = False
        self.session = None
        self.events = queue.Queue()
        self.folder = str(Path.home() / "Downloads")
        root.title("Polygon Tutor v3 · Quick Upload")
        root.geometry("720x500")
        root.minsize(620, 420)
        root.configure(bg="#f5f7fb")
        style = ttk.Style(root)
        style.configure("Primary.TButton", font=("Segoe UI", 13, "bold"), padding=16)
        frame = ttk.Frame(root, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Polygon Tutor", font=("Segoe UI", 22, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Chọn JSON đã chuẩn bị để tự động upload, commit và build.",
                  font=("Segoe UI", 10)).pack(anchor="w", pady=(3, 14))
        self.go = ttk.Button(frame, text="CHỌN JSON VÀ UPLOAD NGAY",
                             style="Primary.TButton", command=self.pick)
        self.go.pack(fill="x")
        self.state = tk.StringVar(value="Sẵn sàng")
        ttk.Label(frame, textvariable=self.state, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(11, 4))
        area = ttk.Frame(frame)
        area.pack(fill="both", expand=True)
        self.log = tk.Text(area, font=("Consolas", 10), wrap="word", bg="#ffffff",
                           fg="#202938", height=9, relief="solid", borderwidth=1, state="disabled")
        scroll = ttk.Scrollbar(area, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(10, 0))
        ttk.Button(bar, text="Tài khoản", command=self.login).pack(side="left")
        ttk.Button(bar, text="Prompt AI", command=self.copy_prompt).pack(side="left", padx=5)
        ttk.Button(bar, text="Copy nhật ký", command=self.copy_log).pack(side="left")
        ttk.Button(bar, text="Mở Polygon", command=lambda: webbrowser.open("https://polygon.codeforces.com/")).pack(side="right")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.pump)

    def append(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", str(text)+"\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def copy(self, data):
        self.root.clipboard_clear()
        self.root.clipboard_append(data)
        self.root.update_idletasks()

    def copy_log(self):
        self.copy(self.log.get("1.0", "end-1c"))

    def copy_prompt(self):
        self.copy(Path(__file__).with_name("PROMPT-AI.txt").read_text(encoding="utf8"))
        self.append("Đã copy prompt. Dán vào ChatGPT và sửa yêu cầu chủ đề/độ khó.")

    def login(self):
        if self.busy:
            return
        key = simpledialog.askstring("Thiết lập một lần", "Polygon API key:", parent=self.root, show="*")
        if not key:
            return
        secret = simpledialog.askstring("Thiết lập một lần", "Polygon API secret:", parent=self.root, show="*")
        if not secret:
            return
        self.session = (key.strip(), secret.strip())
        try:
            account.save(*self.session)
            self.append("Đã lưu key bằng mã hóa của Windows.")
        except (OSError, ValueError) as exc:
            self.append(f"Chỉ dùng key cho phiên hiện tại: {exc}")

    def pick(self):
        if self.busy:
            return
        files = filedialog.askopenfilenames(parent=self.root, title="Chọn bài JSON để upload ngay",
                                            initialdir=self.folder, filetypes=[("Bài Polygon JSON", "*.json")])
        if files:
            self.folder = str(Path(files[0]).parent)
            self.start(files)

    def start(self, files):
        if self.busy or not files:
            return
        try:
            pair = self.session or account.credentials()
        except (ValueError, OSError) as exc:
            self.append(f"Đọc tài khoản thất bại: {exc}")
            pair = None
        if not pair:
            self.login()
            pair = self.session
        if not pair:
            return
        api = Polygon(*pair)
        self.busy = True
        self.go.configure(state="disabled")
        self.state.set(f"Đang xử lý {len(files)} file...")
        def report(line):
            safe = str(line)
            for value in pair:
                if value:
                    safe = safe.replace(value, "[hidden]")
            self.events.put(("log", safe))
        def work():
            try:
                results = publish_batch(files, api, report)
                self.events.put(("done", results))
            except Exception as exc:
                report(exc)
                self.events.put(("done", []))
        threading.Thread(target=work, daemon=True).start()

    def pump(self):
        while not self.events.empty():
            kind, value = self.events.get()
            if kind == "log":
                self.append(value)
            else:
                self.busy = False
                self.go.configure(state="normal")
                complete = sum(status == "READY + VERIFIED" for _, status, _ in value)
                ready = sum(status.startswith("READY") for _, status, _ in value)
                self.state.set(f"Đã xử lý {len(value)} bài · READY {ready} · VERIFIED {complete}")
                self.append("\n--- KẾT QUẢ ---")
                for slug, status, pid in value:
                    self.append(f"{slug} | {status} | ID {pid or '-'}")
        self.root.after(100, self.pump)

    def close(self):
        if not self.busy or messagebox.askyesno("Đang upload", "Thoát lúc này? Bài đã gửi có thể còn đang build hoặc chưa hoàn tất.", parent=self.root):
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = Quick(root)
    if len(sys.argv) > 1:
        root.after(150, lambda: app.start(sys.argv[1:]))
    else:
        root.after(250, app.pick)
    root.mainloop()

