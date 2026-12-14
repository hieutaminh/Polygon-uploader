# Polygon Tutor v4 - Quick Upload + Scoring

## Bổ sung (bản sửa trên máy)

**Một điểm khởi động duy nhất:** nháy đúp `Polygon-Tutor.cmd`. Tool chạy một server nhỏ chỉ trên máy (127.0.0.1) và mở giao diện trong cửa sổ Edge/Chrome. Không có cửa sổ cmd: tool chạy ẩn và tự tắt khoảng 20 giây sau khi đóng giao diện (không tắt khi đang upload/stress). Mở lại `Polygon-Tutor.cmd` khi tool còn chạy thì chỉ mở thêm cửa sổ. Nhật ký nền ở `%LOCALAPPDATA%\PolygonTutorpp.log`. Kéo thả file JSON lên `Polygon-Tutor.cmd` để nhập thẳng vào ngân hàng.

Giao diện có ba tab:
- **Soạn prompt:** cấu hình từng bài bằng nút bấm (chủ đề, độ khó, giới hạn, checker, kiểu chấm, subtask, số test, chuyển đề có sẵn) rồi copy prompt cho ChatGPT/Claude. Prompt kèm khung JSON đã điền sẵn chỉ số test, điểm và `total_tests`.
- **Ngân hàng & Upload:** nhập file JSON hoặc dán JSON từ AI (có kiểm tra), phân loại độ khó/buổi học ngay trong bảng, upload bài mới (build + verify), cập nhật theo ID, chỉ cập nhật điểm, sinh test/stress bằng generator và brute trên máy, xuất CSV cho contest, cấp quyền codeforces, theo dõi package. Nhật ký chạy hiện ở cột phải.
- **Tài khoản:** nhập API key/secret của Polygon, lưu mã hoá DPAPI hoặc chỉ dùng cho phiên hiện tại.

`quick.py`, `studio.py` và `polygon_upload.py` vẫn chạy được riêng bằng dòng lệnh như cũ.

**Chấm đúng cả nhóm:** thêm `"subtask_policy": "complete_group"` (hoặc `"policy"` riêng trong từng subtask). Tool bật test group trên Polygon: sample ở nhóm `0`, subtask k ở nhóm `k` với points policy `COMPLETE_GROUP`. `"depends_on": [1]` khai báo phụ thuộc nhóm. Mặc định vẫn là `each_test` như cũ.

**Số test mong muốn:** thay vì viết tay `test_script`, khai báo
```json
"test_plan": [
  {"generator": "gen", "args": "1000 1000", "count": 6, "subtask": 1},
  {"generator": "gen", "args": "200000 200000", "count": "auto", "subtask": 2}
],
"total_tests": 19
```
Tool sinh mỗi dòng `gen <args> <số thứ tự> > <số thứ tự>` (số thứ tự nối vào cuối làm seed), tự gán test sinh vào subtask, và kiểm tra tổng số test bằng `total_tests`. Một mục được dùng `"count": "auto"` để lấp đủ tổng. Xem `examples/subtask-plan.json`.

## Chấm điểm tự động

Khi cập nhật điểm bài không có subtask, tool kiểm tra đúng tên, chỉ số test và cờ sample nhưng giữ nguyên nội dung test trên Polygon; bài có subtask phải khớp cả input để không chia sai nhóm.

- `total_points`: tổng điểm đề gốc; nếu không khai báo, mặc định 100 điểm.
- Không có subtask: chia đều điểm cho các test không phải sample, làm tròn 2 chữ số và phân bổ phần dư để tổng luôn chính xác. Sample 0 điểm.
- Nếu có subtask, thêm `"subtasks": [{"points": 60, "tests": [2,3,4]}, {"points": 40, "tests": [5,6]}]`. Chỉ số test bắt đầu từ 1, không chứa sample, các nhóm không trùng và phải bao phủ toàn bộ test chấm điểm. Tổng subtask phải bằng `total_points`.
- Với generator dùng một dòng `gen ... > N` cho mỗi test, đánh số liên tiếp sau các test thủ công.
- Để sửa điểm các bài đã upload mà không thay nội dung: kéo các file JSON tương ứng lên `Polygon-Tutor.cmd` rồi chọn 2. Tool xác minh tên và dữ liệu test, cập nhật điểm, kiểm tra lại và commit. Nếu chưa có thông tin tài khoản lưu trên máy, terminal sẽ hỏi key và secret. Không tạo bài mới.

**Dùng hằng ngày:** nhấp đúp `Polygon-Tutor.cmd`, chọn 2 rồi chọn một hoặc nhiều file JSON. Hoặc kéo file JSON thẳng lên file CMD. Cửa sổ sẽ hỏi key/secret nếu chưa từng lưu. Các lần sau tự đọc thông tin đã lưu trên Windows.

Mỗi file được kiểm tra, tạo problem, upload nội dung/solution/checker/test/validator (nếu có), commit, gửi build có verify và tự theo dõi. Nếu chọn nhiều file, tất cả build được gửi trước khi theo dõi từng build. Bài trùng tên bị từ chối để tránh sửa nhầm bài cũ. Xem kết quả và ID trong nhật ký. Bài lỗi không chặn các bài tiếp theo. Có thể bấm Copy nhật ký để gửi lỗi cho AI.

**Nhờ AI soạn bài:** bấm Prompt AI để copy schema tối thiểu, dán vào ChatGPT cùng yêu cầu. Tải JSON mà AI tạo rồi chọn ngay trong tool. Không cần OpenAI API key. Checker token mặc định sẽ được dùng nếu JSON không khai báo checker (chỉ phù hợp bài có output xác định chính xác). Main solution và test input vẫn phải có trong JSON, AI có thể tạo chúng. Nếu có generators/test_script, tool tự upload chúng. Với bài đặc biệt, yêu cầu AI cung cấp checker và validator phù hợp.

**Tính năng nâng cao:** mở `Polygon-Tutor.cmd`, chọn 3 để dùng giao diện quản lý v2 có sẵn. Hướng dẫn bên dưới áp dụng cho chế độ nâng cao. Dữ liệu key/ngân hàng v2 trong LocalAppData được dùng lại.

Giải nén ZIP vào một thư mục riêng trên Windows. Cài Python 3.10+ có Tcl/Tk. Nhấp **Polygon-Tutor.cmd** (chọn 3) hoặc chạy `python studio.py`. G++ trong PATH chỉ cần cho stress C++ cục bộ.

## Buổi học đầu tiên

1. Chọn **Nhập JSON** và chọn `examples/array.json`, hoặc chọn nhiều bài v1 cùng lúc. Mỗi bài được lưu nguyên nội dung và các source vào ngân hàng trên máy. Nhập lại cùng slug sẽ thay nội dung bản cục bộ, giữ nhãn và Polygon ID.
2. Chọn bài rồi bấm **Phân loại** để điền độ khó và buổi học. Ô tìm kiếm lọc theo tên bài, slug, tag, độ khó hoặc buổi học.
3. Với bài mảng đi kèm, chọn **Sinh test / Stress**, chọn `examples/array_gen.py` và `examples/array_brute.py`. Thử 20 seed, size 25. Chọn tên file JSON mới để lưu bộ test và cập nhật ngân hàng. Nếu bỏ qua file xuất, chương trình chỉ đối chiếu lời giải. Mỗi generator và brute phải phù hợp với chính bài đang chọn.
4. **Tài khoản Polygon** nhận key và secret. Chọn lưu để Windows bảo vệ cặp key bằng DPAPI theo người dùng hiện tại. CLI ưu tiên cặp biến môi trường, kế tiếp là key đã lưu, cuối cùng mới hỏi trong terminal. Để bỏ key đã lưu, xóa riêng `%LOCALAPPDATA%\PolygonTutor\account.dpapi`. Ngân hàng nằm tại `problems.sqlite` trong cùng thư mục. Sao lưu cơ sở dữ liệu khi đã đóng ứng dụng.
5. Giữ Ctrl để chọn nhiều bài rồi bấm **Upload bài đã chọn**. Mỗi bài được tạo, commit và build với verify. Nhật ký hiển thị từng ID, trạng thái package và thông tin verification. Nếu bài mảng của bạn đã có trên Polygon, chọn **Cập nhật theo ID** rồi nhập ID cũ.
6. Trong **Đưa vào contest**, dán URL contest/group/Gym và chọn nơi xuất CSV. Mở trang quản lý contest bằng tài khoản có quyền và nhập các bài Polygon theo danh sách. Lấy link package chính xác từ Polygon nếu giao diện import yêu cầu. ID trong CSV là ID problem trên Polygon. API công khai của Codeforces chưa cung cấp thao tác thêm bài vào contest.

## Soạn đề theo yêu cầu

Nút **Prompt soạn bài** tạo prompt theo số bài, chủ đề và kiến thức học sinh, kèm ví dụ JSON. Dán vào ChatGPT rồi nhập những file đã tạo vào ngân hàng.

Nếu có OpenAI API key riêng, đặt biến môi trường `OPENAI_API_KEY` và chạy lệnh dưới đây với tên model mà tài khoản API của bạn được phép dùng. Mỗi bài gọi API một lần và tính phí theo tài khoản đó. Mỗi bản nháp đã kiểm tra cấu trúc sẽ được lưu ngay vào thư mục đích. Review đề, source, sample và stress trước khi upload.

```powershell
python author.py "8 bài mảng một chiều từ dễ đến khó cho học sinh đã biết vòng lặp" --count 8 --model MODEL_ID --out drafts
```

## CLI và tương thích

```powershell
python polygon_upload.py examples/array.json
python polygon_upload.py bai1.json bai2.json --upload --build --wait --keep-going
python polygon_upload.py bai1.json --upload --update 123456 --build --wait
python polygon_upload.py --watch 123456 987654
python qa.py examples/array.json examples/array_gen.py --brute examples/array_brute.py --rounds 100 --size 25 --seed 42 --out array-tested.json
```

Thay ID ví dụ bằng ID thật. Chế độ mặc định chỉ kiểm tra JSON. Lệnh v1 `--upload --build` vẫn gửi yêu cầu build rồi trả quyền điều khiển. Thêm `--wait` để theo dõi tới 15 phút. Dùng `--watch PROBLEM_ID PACKAGE_ID` để theo dõi tiếp. Các lệnh đọc thử lại tối đa ba lần với lỗi kết nối hoặc HTTP tạm thời. Sau lỗi ghi, dùng ID trong nhật ký để xem working copy trước khi tiếp tục. `--keep-going` cho phép batch chạy tiếp sau lỗi Polygon của một bài. Lỗi định dạng ở bước kiểm tra đầu vào dừng cả batch trước upload.

Cập nhật yêu cầu ID, slug, quyền ghi phù hợp và working copy sạch. Tool cập nhật các source theo tên, test thủ công theo chỉ số tính từ 1, script nếu được khai báo. Thay script có thể thay danh sách test sinh. Các file/test thủ công dư và trường tùy chọn bỏ trống có thể vẫn còn trên Polygon. Dùng `--draft` thay cho `--build --wait` để review working copy trước khi commit. Khi cần bỏ test cũ, kiểm tra và xóa trong Polygon.

## Hai cách sinh test

- **Generator trên Polygon.** Xem `examples/native-generator.json`. `generators` dùng cùng định dạng source với solution, `test_script` là script Polygon. Ví dụ có 7 test thủ công và dùng generator cho test 8–10. Dành riêng chỉ số cho test sinh.
- **Generator trên máy.** `qa.py` chạy source Python hoặc C++17 do bạn chọn với hai tham số `seed size`, lấy stdout làm input. Brute và main đọc stdin. Chế độ stress dùng so sánh theo token, phù hợp bài có một đáp án xác định. Khi sai, xem input, seed, size và lỗi trong thư mục counterexample mà tool in ra. Generator chạy tối đa 10 giây, mỗi lời giải tối đa 5 giây mỗi seed. Các source này chạy bằng quyền người dùng hiện tại, nên kiểm tra source trước khi chạy. Test sinh cục bộ sẽ được validator kiểm tra trên Polygon khi build.

Các giới hạn, đề, code, validator và sample của manifest v1 tiếp tục dùng theo `example.json`. Chạy suite cục bộ bằng `python -m unittest -v`.

Tài liệu chính thức: https://codeforces.github.io/polygon-misc/API và https://codeforces.com/apiHelp/methods

