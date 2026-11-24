"""Seeded local generation and differential testing of trusted problem sources."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from polygon_upload import load_problem, require, UploadError


def portable(path):
    p = load_problem(path)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    for key in ("solution", "checker", "validator"):
        if p[key]:
            if key not in data:
                data[key] = {"name": p[key]["name"]}
            data[key].pop("path", None)
            data[key]["code"] = p[key]["file"]
    for raw, resolved in zip(data.get("generators", []), p["generators"]):
        raw.pop("path", None)
        raw["code"] = resolved["file"]
    return data


def program(path, directory, name):
    if path.suffix.lower() == ".py":
        return [sys.executable, "-I", str(path.resolve())]
    require(path.suffix.lower() in (".cpp", ".cc", ".cxx"), "Use Python or standalone C++17 for local QA")
    output = directory / (name + ".exe")
    subprocess.run(["g++", "-std=c++17", "-O2", str(path), "-o", str(output)], check=True, timeout=90)
    return [str(output)]


def run(cmd, data, timeout):
    p = subprocess.run(cmd, input=data, capture_output=True, encoding="utf-8", timeout=timeout)
    require(p.returncode == 0, f"Exit {p.returncode}: {p.stderr[:1000]}")
    return p.stdout


def qa(path, generator, brute, rounds, first, size, output=None, failures=None):
    require(rounds > 0 and size > 0, "Choose positive case count and size")
    data = portable(path)
    require(not output or not output.exists(), "Choose a new output filename")
    seen = {t["input"].rstrip("\r\n") for t in data["tests"]}
    original = len(seen)
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        gen = program(generator, work, "generator")
        if brute:
            main = work / ("candidate" + Path(data["solution"]["name"]).suffix)
            main.write_text(data["solution"]["code"], encoding="utf-8")
            candidate = program(main, work, "optimized")
            oracle = program(brute, work, "oracle")
        for seed in range(first, first + rounds):
            inp = ""
            try:
                inp = run([*gen, str(seed), str(size)], "", 10)
                require(inp.strip(), "Generator returned empty input")
                if brute:
                    expected = run(oracle, inp, 5)
                    actual = run(candidate, inp, 5)
                    require(actual.split() == expected.split(), f"Expected {expected[:500]!r}, got {actual[:500]!r}")
            except (UploadError, subprocess.TimeoutExpired) as exc:
                folder = Path(tempfile.mkdtemp(prefix=f"counterexample-{seed}-", dir=failures or path.parent))
                (folder / "input.txt").write_text(inp, encoding="utf-8")
                (folder / "failure.txt").write_text(f"seed={seed} size={size}\n{exc}", encoding="utf-8")
                raise UploadError(f"Failed seed {seed}. Details: {folder}") from None
            normalized = inp.rstrip("\r\n")
            if output and normalized not in seen:
                data["tests"].append({"input": normalized + "\n"})
                seen.add(normalized)
        if output:
            require(len(seen) <= 1000, "Polygon supports at most 1000 tests")
            with output.open("x", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"Added {len(seen)-original} distinct tests to {output}")
    print(f"Completed {rounds} seeds starting at {first}.")


def main():
    p = argparse.ArgumentParser(description="Run trusted local generators and compare single-answer token output")
    p.add_argument("manifest", type=Path)
    p.add_argument("generator", type=Path)
    p.add_argument("--brute", type=Path)
    p.add_argument("--rounds", type=int, default=100)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--size", type=int, default=20)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    if not a.brute and not a.out:
        p.error("Supply --brute for stress testing or --out to save tests")
    qa(a.manifest, a.generator, a.brute, a.rounds, a.seed, a.size, a.out)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError, UploadError) as exc:
        sys.exit(str(exc))

