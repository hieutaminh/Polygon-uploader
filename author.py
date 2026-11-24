"""Draft a batch of portable Polygon Tutor manifests using the OpenAI Responses API."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from polygon_upload import load_problem, require, UploadError


def draft(topic, count, folder, model, log=print):
    key = os.getenv("OPENAI_API_KEY")
    require(key, "Set OPENAI_API_KEY for AI drafting, or use Prompt soạn bài with ChatGPT.")
    require(1 <= count <= 20, "Choose 1..20 problems")
    folder.mkdir(parents=True, exist_ok=True)
    example = Path(__file__).with_name("example.json").read_text(encoding="utf-8")
    titles = []
    for number in range(1, count+1):
        prompt = (f"Soạn bài lập trình gốc {number}/{count} cho yêu cầu sau: {topic}. "
                  f"Các bài đã tạo: {titles}. Tăng dần độ khó theo thứ tự. "
                  "Trả về duy nhất JSON theo mẫu, đầy đủ code C++ inline, chỉ manual tests, "
                  "checker, validator, ví dụ và test biên. Đề tiếng Việt. Mẫu:\n" + example)
        prompt += "\nScoring: use total_points from the original problem if specified, otherwise 100. For explicit subtasks add subtasks: [{points: number, tests: [one-based non-sample test indices]}]; these must be disjoint, cover every scored test, and sum to total_points. Samples are unscored."
        req = Request("https://api.openai.com/v1/responses",
                      data=json.dumps({"model":model,"input":prompt,"store":False,
                                       "text":{"format":{"type":"json_object"}}}).encode(),
                      headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
        try:
            with urlopen(req,timeout=180) as response:
                result = json.load(response)
        except HTTPError as exc:
            raise UploadError(f"OpenAI HTTP {exc.code}: check model, API access and quota.") from None
        require(result.get("status") == "completed", "AI response was incomplete")
        content = "".join(c["text"] for m in result["output"] for c in m.get("content",[])
                          if c.get("type") == "output_text")
        obj = json.loads(content)
        require(isinstance(obj,dict) and re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*",obj.get("name","")), "Invalid problem slug")
        for source in [obj.get("checker"),obj.get("solution"),obj.get("validator"),*obj.get("generators",[])]:
            require(isinstance(source,dict) and "code" in source and "path" not in source, "AI sources must be inline")
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp) / "draft.json"
            tmp.write_text(content, encoding="utf-8")
            load_problem(tmp)
        target = folder / (obj["name"]+".json")
        with target.open("x",encoding="utf-8") as f:
            json.dump(obj,f,ensure_ascii=False,indent=2)
        titles.append(obj["statement"]["title"])
        log(f"Draft {number}/{count}: {target}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("topic")
    p.add_argument("--model",required=True)
    p.add_argument("--count",type=int,default=1)
    p.add_argument("--out",type=Path,default=Path("drafts"))
    a = p.parse_args()
    try:
        draft(a.topic,a.count,a.out,a.model)
    except (UploadError,ValueError,OSError) as exc:
        p.exit(1,str(exc)+"\n")

