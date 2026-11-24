"""Windows desktop workbench for Polygon Tutor."""
import csv
import json
import queue
import re
import tempfile
import threading
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog as fd, messagebox as msg, simpledialog as ask

import account
import bank
from polygon_upload import Polygon, load_problem, upload, watch
from qa import qa


class Studio:
    def __init__(self, root):
        self.root = root
        root.title("Polygon Tutor · Ngân hàng bài tập")
        root.geometry("1000x620")
        self.events = queue.Queue()
        self.busy = False
        self.session = None
        header = ttk.Frame(root, padding=8)
        header.pack(fill="x")
        ttk.Label(header, text="Tìm bài / chủ đề / buổi học").pack(side="left")
        self.search = tk.StringVar()
        ttk.Entry(header, textvariable=self.search).pack(side="left", fill="x", expand=True, padx=8)
        self.search.trace_add("write", lambda *_: self.refresh())
        ttk.Button(header, text="Tài khoản Polygon", command=self.login).pack(side="right")
        self.tree = ttk.Treeview(root, columns=("title","tags","difficulty","lesson","pid"), show="headings")
        for col, label, width in zip(self.tree["columns"], ["Tên bài","Chủ đề","Độ khó","Buổi học","Polygon ID"], [310,190,90,120,85]):
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width)
        self.tree.pack(fill="both", expand=True, padx=8)
        for actions in [
            [("Nhập JSON", self.add), ("Xuất JSON", self.export), ("Phân loại", self.edit), ("Prompt soạn bài", self.prompt), ("Sinh test / Stress", self.quality)],
            [("Upload bài đã chọn", self.create), ("Cập nhật theo ID", self.update), ("Theo dõi package", self.monitor), ("Đưa vào contest", self.contest)]
        ]:
            bar = ttk.Frame(root, padding=4)
            bar.pack(fill="x")
            for label, action in actions:
                ttk.Button(bar, text=label, command=lambda fn=action: self.dispatch(fn)).pack(side="left", padx=2)
        self.logbox = tk.Text(root, height=8, wrap="word", state="disabled")
        self.logbox.pack(fill="x", padx=8, pady=6)
        self.refresh()
        root.after(100, self.pump)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        if not self.busy or msg.askyesno("Thoát", "Tác vụ đang chạy. Thoát và kiểm tra trạng thái trên Polygon sau?"):
            self.root.destroy()

    def dispatch(self, fn):
        try:
            if self.busy:
                raise ValueError("Chờ tác vụ hiện tại hoàn tất.")
            fn()
        except Exception as exc:
            msg.showerror("Polygon Tutor", str(exc))

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for row in bank.rows(self.search.get()):
            self.tree.insert("", "end", iid=row["slug"], values=[row[k] or "" for k in self.tree["columns"]])

    def chosen(self, single=False):
        slugs = self.tree.selection()
        if not slugs or (single and len(slugs) != 1):
            raise ValueError("Chọn một bài." if single else "Chọn ít nhất một bài.")
        return slugs

    def pump(self):
        while not self.events.empty():
            line = self.events.get()
            if line is None:
                self.busy = False
                self.refresh()
            else:
                self.logbox.configure(state="normal")
                self.logbox.insert("end", str(line)+"\n")
                self.logbox.see("end")
                self.logbox.configure(state="disabled")
        self.root.after(100, self.pump)

    def run(self, fn):
        self.busy = True
        def worker():
            try:
                fn()
            except Exception as exc:
                self.events.put(f"Lỗi: {exc}")
            finally:
                self.events.put(None)
        threading.Thread(target=worker, daemon=True).start()

    def add(self):
        for p in fd.askopenfilenames(filetypes=[("Bài tập JSON","*.json")]):
            self.events.put("Đã nhập "+bank.put(Path(p)))
        self.refresh()

    def export(self):
        slug, = self.chosen(True)
        path = fd.asksaveasfilename(initialfile=slug+".json", defaultextension=".json")
        if path:
            Path(path).write_text(bank.manifest(slug), encoding="utf-8")

    def edit(self):
        slug, = self.chosen(True)
        values = self.tree.item(slug, "values")
        difficulty = ask.askstring("Phân loại","Độ khó", initialvalue=values[2])
        if difficulty is None:
            return
        lesson = ask.askstring("Phân loại","Buổi học", initialvalue=values[3])
        if lesson is not None:
            bank.classify(slug, difficulty, lesson)
            self.refresh()

    def prompt(self):
        topic = ask.askstring("Soạn bài với ChatGPT", "Số bài, chủ đề, trình độ học sinh và kiến thức đã học")
        if topic:
            schema = Path(__file__).with_name("example.json").read_text(encoding="utf-8")
            self.root.clipboard_clear()
            self.root.clipboard_append("Soạn bộ bài lập trình theo yêu cầu sau: "+topic+
                ". Mỗi bài là một file JSON riêng đúng dạng ví dụ dưới đây, slug riêng. Viết đề tiếng Việt, solution, checker, validator, test biên và sample đúng. Cung cấp thêm generator Python nhận seed size qua argv và brute Python đọc stdin để stress.\\n"+schema)
            self.events.put("Đã copy prompt kèm mẫu JSON. Dán vào ChatGPT, tải bài rồi chọn Nhập JSON.")

    def login(self):
        key = ask.askstring("Polygon", "Polygon API key", show="*")
        if not key:
            return
        secret = ask.askstring("Polygon", "Polygon API secret", show="*")
        if not secret:
            return
        self.session = (key.strip(), secret.strip())
        if msg.askyesno("Tài khoản", "Lưu cặp key cho tài khoản Windows hiện tại?"):
            try:
                account.save(*self.session)
            except Exception as exc:
                msg.showerror("Lưu key",str(exc))

    def api(self):
        pair = self.session or account.credentials()
        if not pair:
            self.login()
            pair = self.session
        return Polygon(*pair) if pair else None

    def create(self):
        self.publish(None)

    def update(self):
        slug, = self.chosen(True)
        existing = self.tree.item(slug, "values")[-1]
        pid = ask.askinteger("Cập nhật", "Polygon problem ID", initialvalue=existing or None, minvalue=1)
        if pid:
            self.publish(pid)

    def publish(self, pid):
        slugs = self.chosen(single=pid is not None)
        if not msg.askyesno("Polygon", f"{'Cập nhật ID '+str(pid) if pid else 'Tạo bài mới'}, commit và build cho {len(slugs)} bài đã chọn?"):
            return
        api = self.api()
        if not api:
            return
        def job():
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "manifest.json"
                for slug in slugs:
                    try:
                        path.write_text(bank.manifest(slug), encoding="utf-8")
                        problem = load_problem(path)
                        remote = upload(api, problem, update=pid, build=True, wait=True,
                                        log=self.events.put, on_target=lambda target: bank.bind(slug, target))
                        self.events.put(f"Xong {slug} · Polygon ID {remote}")
                    except Exception as exc:
                        self.events.put(f"{slug}: {exc}")
        self.run(job)

    def monitor(self):
        pid = ask.askinteger("Theo dõi","Problem ID",minvalue=1)
        if pid:
            pkg = ask.askinteger("Theo dõi","Package ID",minvalue=1)
            if pkg:
                api = self.api()
                if api:
                    self.run(lambda: watch(api, pid, pkg, log=self.events.put))

    def quality(self):
        slug, = self.chosen(True)
        gen = fd.askopenfilename(title="Chọn generator tin cậy (nhận seed và size)",filetypes=[("Source","*.py *.cpp *.cc *.cxx")])
        if not gen:
            return
        brute = fd.askopenfilename(title="Chọn brute để stress, hoặc Cancel để chỉ sinh test",filetypes=[("Source","*.py *.cpp *.cc *.cxx")])
        rounds = ask.askinteger("QA","Số seed",initialvalue=100,minvalue=1)
        if not rounds:
            return
        size = ask.askinteger("QA","Size truyền vào generator",initialvalue=20,minvalue=1)
        if not size:
            return
        out = fd.asksaveasfilename(title="Lưu bộ test mới (Cancel để chỉ stress)",initialfile=slug+"-tested.json",defaultextension=".json")
        if not out and not brute:
            return
        def job():
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "input.json"
                path.write_text(bank.manifest(slug), encoding="utf-8")
                qa(path, Path(gen), Path(brute) if brute else None, rounds, 1, size,
                   Path(out) if out else None, account.data_dir())
                if out:
                    bank.put(Path(out))
                self.events.put(f"Đã kiểm tra {rounds} seed cho {slug}" if brute else f"Đã sinh test cho {slug}")
        self.run(job)

    def contest(self):
        slugs = self.chosen()
        url = ask.askstring("Contest", "Dán URL contest hoặc Gym của bạn trên codeforces.com")
        if not url:
            return
        if not re.fullmatch(r"https://codeforces\.com/(?:group/[A-Za-z0-9]+/contest|contest|gym)/\d+/?", url):
            raise ValueError("Kiểm tra lại URL contest.")
        path = fd.asksaveasfilename(initialfile="contest-problems.csv", defaultextension=".csv")
        if path:
            with open(path,"w",encoding="utf-8-sig",newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Problem slug","Tên bài","Polygon ID","Contest"])
                for slug in slugs:
                    values = self.tree.item(slug,"values")
                    writer.writerow([slug,values[0],values[-1],url])
            webbrowser.open(url)
            self.events.put("Đã xuất danh sách. Trong trang quản lý contest, thêm các bài từ Polygon.")


if __name__ == "__main__":
    root = tk.Tk()
    app = Studio(root)
    root.mainloop()

