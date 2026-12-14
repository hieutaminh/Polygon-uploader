#!/usr/bin/env python3
"""Upload original programming problems to Polygon using its official API."""

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import string
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


BASE_URL = "https://polygon.codeforces.com/api/"
DEFAULT_CHECKER = {
    "name": "token_checker.cpp",
    "code": '#include "testlib.h"\nint main(int argc, char** argv) {\n'
            '  registerTestlibCmd(argc, argv);\n'
            '  while (!ans.seekEof()) {\n'
            '    std::string expected = ans.readToken();\n'
            '    if (ouf.seekEof()) quitf(_wa, "Missing output");\n'
            '    if (ouf.readToken() != expected) quitf(_wa, "Wrong token");\n'
            '  }\n'
            '  if (!ouf.seekEof()) quitf(_wa, "Extra output");\n'
            '  quitf(_ok, "Correct output");\n}\n'
}


class UploadError(Exception):
    pass


# Subtask scoring: "each_test" = mỗi test đúng được điểm riêng;
# "complete_group" = chỉ được điểm của nhóm khi đúng mọi test trong nhóm.
POLICIES = {"each_test": "EACH_TEST", "complete_group": "COMPLETE_GROUP"}


def require(condition, message):
    if not condition:
        raise UploadError(message)


def nonempty(value, label):
    require(isinstance(value, str) and bool(value.strip()), f"{label}: expected nonempty text")
    return value


def source(entry, folder, label):
    require(isinstance(entry, dict), f"{label}: expected object")
    name = nonempty(entry.get("name"), f"{label}.name")
    require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)), f"{label}: invalid filename")
    require(("code" in entry) != ("path" in entry), f"{label}: use exactly one of code or path")
    if "path" in entry:
        relative = Path(nonempty(entry["path"], f"{label}.path"))
        path = (folder / relative).resolve()
        require(not relative.is_absolute() and path.is_relative_to(folder), f"{label}: path must stay inside problem folder")
        code = path.read_text(encoding="utf-8-sig")
    else:
        code = nonempty(entry["code"], f"{label}.code")
    result = {"name": name, "file": nonempty(code, label)}
    if "source_type" in entry:
        result["sourceType"] = nonempty(entry["source_type"], f"{label}.source_type")
    return result


def assign_points(data, tests):
    def cents(value, label):
        try:
            amount = Decimal(str(value))
            require(amount.is_finite() and 0 < amount < 10**9 and amount * 100 == int(amount * 100), f"{label}: use a positive value with at most 2 decimal places")
            return int(amount * 100)
        except (InvalidOperation, ValueError):
            raise UploadError(f"{label}: expected a valid point value") from None

    total = cents(data.get("total_points", 100), "total_points")
    eligible = {i for i, t in enumerate(tests, 1) if not t["testUseInStatements"]}
    require(bool(eligible), "At least one non-sample test is required for scoring")
    for t in tests:
        t["testPoints"] = "0.00"
        t.pop("testGroup", None)

    def distribute(indices, amount):
        require(amount >= len(indices), "Too many tests for positive scores at 0.01-point precision")
        base, remainder = divmod(amount, len(indices))
        for j, i in enumerate(sorted(indices)):
            tests[i - 1]["testPoints"] = f"{Decimal(base + (j < remainder)) / 100:.2f}"

    subtasks = data.get("subtasks")
    if subtasks is None:
        distribute(eligible, total)
        return []
    require(isinstance(subtasks, list) and bool(subtasks), "subtasks must be a nonempty list")
    default_policy = data.get("subtask_policy", "each_test")
    require(default_policy in POLICIES, "subtask_policy must be 'each_test' or 'complete_group'")
    covered, allocated = set(), 0
    groups = [{"group": "0", "pointsPolicy": "EACH_TEST", "feedbackPolicy": "COMPLETE", "dependencies": ""}]
    for j, sub in enumerate(subtasks, 1):
        require(isinstance(sub, dict), f"subtask {j}: expected object")
        amount = cents(sub.get("points"), f"subtask {j}.points")
        indices = sub.get("tests")
        require(isinstance(indices, list) and bool(indices) and all(type(i) is int for i in indices), f"subtask {j}.tests: expected nonempty list of 1-based test indices")
        indices_set = set(indices)
        require(len(indices_set) == len(indices) and indices_set <= eligible and not indices_set & covered, f"subtask {j}: test indices must be unique, non-sample and disjoint")
        policy = sub.get("policy", default_policy)
        require(policy in POLICIES, f"subtask {j}.policy must be 'each_test' or 'complete_group'")
        depends = sub.get("depends_on", [])
        require(isinstance(depends, list) and all(type(d) is int and 1 <= d < j for d in depends),
                f"subtask {j}.depends_on: expected list of earlier subtask numbers")
        distribute(indices_set, amount)
        for i in indices_set:
            tests[i - 1]["testGroup"] = str(j)
        groups.append({"group": str(j), "pointsPolicy": POLICIES[policy],
                       "feedbackPolicy": "ICPC" if policy == "complete_group" else "COMPLETE",
                       "dependencies": ",".join(str(d) for d in sorted(set(depends)))})
        covered.update(indices_set)
        allocated += amount
    require(covered == eligible, "Subtasks must cover every non-sample test")
    require(allocated == total, "Subtask points must add up to total_points")
    for t in tests:
        t.setdefault("testGroup", "0")
    return groups


def expand_test_plan(data, manual_count, generator_names):
    """Turn "test_plan" (+ optional "total_tests") into Polygon script lines.

    Each entry: {"generator": "gen", "args": "10 1000", "count": 5, "subtask": 2}.
    One entry may use "count": "auto" to fill up to total_tests. A distinct
    number is appended as the last argument so every line yields a new test.
    Returns (script, subtasks) where subtasks has generated indices appended.
    """
    plan = data.get("test_plan")
    script = data.get("test_script") or ""
    subtasks = data.get("subtasks")
    total = data.get("total_tests")
    existing = [line for line in script.splitlines() if line.strip()]
    if plan is None:
        if total is not None:
            require(type(total) is int and total == manual_count + len(existing),
                    f"total_tests={total} but manifest has {manual_count + len(existing)} tests")
        return data.get("test_script"), subtasks
    require(isinstance(plan, list) and bool(plan), "test_plan must be a nonempty list")
    require(total is None or (type(total) is int and 1 <= total <= 1000), "total_tests must be 1..1000")
    subtasks = [dict(s, tests=list(s.get("tests", []))) for s in subtasks] if isinstance(subtasks, list) else subtasks
    autos = [e for e in plan if isinstance(e, dict) and e.get("count") == "auto"]
    require(len(autos) <= 1, "Only one test_plan entry may use count 'auto'")
    fixed = 0
    for k, entry in enumerate(plan, 1):
        require(isinstance(entry, dict), f"test_plan[{k}]: expected object")
        if entry.get("count") != "auto":
            require(type(entry.get("count")) is int and entry["count"] >= 1, f"test_plan[{k}].count: positive integer or 'auto'")
            fixed += entry["count"]
    if autos:
        require(total is not None, "count 'auto' needs total_tests")
        remaining = total - manual_count - len(existing) - fixed
        require(remaining >= 1, f"total_tests={total} leaves no room for the 'auto' entry")
    index = manual_count + len(existing)
    lines = list(existing)
    for k, entry in enumerate(plan, 1):
        gen = nonempty(entry.get("generator"), f"test_plan[{k}].generator")
        require(gen in generator_names, f"test_plan[{k}]: unknown generator '{gen}' (use file name without extension)")
        args = entry.get("args", "")
        require(isinstance(args, str) and ">" not in args and "\n" not in args, f"test_plan[{k}].args: one line, no '>'")
        count = remaining if entry.get("count") == "auto" else entry["count"]
        target = entry.get("subtask")
        if target is not None:
            require(isinstance(subtasks, list) and type(target) is int and 1 <= target <= len(subtasks),
                    f"test_plan[{k}].subtask: expected a subtask number 1..{len(subtasks) if isinstance(subtasks, list) else 0}")
        for _ in range(count):
            index += 1
            lines.append(" ".join(x for x in (gen, args.strip(), str(index)) if x) + f" > {index}")
            if target is not None:
                subtasks[target - 1]["tests"].append(index)
    require(index <= 1000, "Polygon supports at most 1000 tests")
    require(total is None or index == total, f"total_tests={total} but plan produces {index} tests")
    return "\n".join(lines), subtasks


def score_plan(data, tests, script=None, groups=None):
    rows = [dict(t) for t in tests]
    if script:
        generated = []
        for line in script.splitlines():
            if not line.strip():
                continue
            match = re.search(r">\s*([0-9]+)\s*$", line)
            require(match is not None, "Scored generator scripts must use an explicit ' > testIndex' on each line")
            generated.append(int(match.group(1)))
        require(sorted(generated) == list(range(len(rows) + 1, len(rows) + len(generated) + 1)), "Generated test indices must follow manual tests consecutively")
        rows.extend({"testIndex": i, "testUseInStatements": False} for i in sorted(generated))
    found = assign_points(data, rows)
    if groups is not None:
        groups.extend(found)
    return rows


def load_problem(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    require(isinstance(data, dict), "Manifest must be a JSON object")
    slug = nonempty(data.get("name"), "name")
    require(bool(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug)), "name must be a lowercase hyphenated slug")
    statement = data.get("statement")
    require(isinstance(statement, dict), "statement must be an object")
    title = nonempty(statement.get("title"), "statement.title")
    require(not any(c in title for c in "\r\n\u2028\u2029"), "title must be one line")
    st = {"lang": nonempty(statement.get("language", "english"), "statement.language"), "encoding": "UTF-8", "name": title}
    for key in ("legend", "input", "output"):
        st[key] = nonempty(statement.get(key), f"statement.{key}")
    for key in ("notes", "tutorial"):
        if key in statement:
            require(isinstance(statement[key], str), f"statement.{key} must be text")
            st[key] = statement[key]
    tl = data.get("time_limit_ms", 1000)
    ml = data.get("memory_limit_mb", 256)
    require(type(tl) is int and 250 <= tl <= 15000 and tl % 50 == 0, "time_limit_ms must be 250..15000, divisible by 50")
    require(type(ml) is int and 4 <= ml <= 1024, "memory_limit_mb must be 4..1024")
    solution = source(data.get("solution"), path.parent, "solution")
    checker = source(data.get("checker", DEFAULT_CHECKER), path.parent, "checker")
    validator = source(data["validator"], path.parent, "validator") if "validator" in data else None
    require(not validator or validator["name"] != checker["name"], "checker and validator filenames must differ")
    tags = data.get("tags", [])
    require(isinstance(tags, list) and all(isinstance(x, str) and x.strip() and "," not in x for x in tags), "tags must be a list of nonempty strings without commas")
    tests = data.get("tests")
    require(isinstance(tests, list) and 1 <= len(tests) <= 1000, "tests must contain 1..1000 test objects")
    seen = set()
    normalized = []
    for i, t in enumerate(tests, 1):
        require(isinstance(t, dict), f"test {i}: expected object")
        inp = nonempty(t.get("input"), f"tests[{i}].input").replace("\r\n", "\n").replace("\r", "\n")
        if not inp.endswith("\n"):
            inp += "\n"
        require(inp not in seen, f"test {i}: duplicate input")
        seen.add(inp)
        sample = t.get("sample", False)
        require(type(sample) is bool, f"test {i}: sample must be true/false")
        row = {"testset": "tests", "testIndex": i, "testInput": inp, "testUseInStatements": sample}
        if sample:
            output = nonempty(t.get("output"), f"tests[{i}].output")
            row.update(testInputForStatements=inp, testOutputForStatements=output, verifyInputOutputForStatements=True)
        normalized.append(row)
    require(any(t["testUseInStatements"] for t in normalized), "At least one sample is required")
    generators = [source(item, path.parent, "generator") for item in data.get("generators", [])]
    script, subtasks = expand_test_plan(data, len(normalized), {g["name"].rsplit(".", 1)[0] for g in generators})
    require(bool(generators) == bool(script), "Provide generators together with test_script or test_plan")
    if generators:
        nonempty(script, "test_script")
    scoring = {k: data[k] for k in ("total_points", "subtask_policy") if k in data}
    if subtasks is not None:
        scoring["subtasks"] = subtasks
    groups = []
    plan = score_plan(scoring, normalized, script, groups)
    for row, scored in zip(normalized, plan):
        row["testPoints"] = scored["testPoints"]
        if "testGroup" in scored:
            row["testGroup"] = scored["testGroup"]
    names = [checker["name"], *(g["name"] for g in generators)]
    if validator:
        names.append(validator["name"])
    require(len(names) == len(set(names)), "Source filenames must be unique")
    return {"name": slug, "statement": st, "limits": {"timeLimit": tl, "memoryLimit": ml, "interactive": False}, "solution": solution, "checker": checker, "validator": validator, "tags": tags, "tests": normalized, "generators": generators, "script": script, "scoring": scoring, "score_plan": plan, "groups": groups}


def signed_parameters(method, parameters, key, secret, *, stamp=None, nonce=None):
    def stringify(value):
        return str(value).lower() if isinstance(value, bool) else str(value)
    values = {k: stringify(v) for k, v in parameters.items()}
    values.update(apiKey=key, time=str(int(time.time()) if stamp is None else stamp))
    prefix = nonce or "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(6))
    canonical = "&".join(f"{k}={v}" for k, v in sorted(values.items()))
    digest = hashlib.sha512(f"{prefix}/{method}?{canonical}#{secret}".encode("utf-8")).hexdigest()
    values["apiSig"] = prefix + digest
    return values


class Polygon:
    def __init__(self, key, secret):
        self.key, self.secret = key, secret
        self.last_request = 0.0

    def call(self, method, **parameters):
        reads = {"problems.list", "problem.packages", "problem.invocations", "problem.invocation", "problem.tests", "problem.accesses"}
        for attempt in range(3):
            try:
                return self._send(method, parameters)
            except TransientError:
                if method not in reads or attempt == 2:
                    raise
                time.sleep(2 ** attempt)

    def _send(self, method, parameters):
        time.sleep(max(0, 2.0 - (time.monotonic() - self.last_request)))
        data = urlencode(signed_parameters(method, parameters, self.key, self.secret)).encode("utf-8")
        req = Request(BASE_URL + method, data=data, headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8", "User-Agent": "PolygonTutorUploader/1.0"}, method="POST")
        self.last_request = time.monotonic()
        try:
            with urlopen(req, timeout=60) as response:
                raw = response.read()
        except HTTPError as exc:
            raw = exc.read()
            try:
                message = json.loads(raw).get("comment", f"HTTP {exc.code}")
            except (ValueError, AttributeError):
                message = f"HTTP {exc.code}"
            error = TransientError if exc.code in (429, 500, 502, 503, 504) else UploadError
            raise error(f"{method}: {message}") from None
        except (URLError, TimeoutError) as exc:
            raise TransientError(f"{method}: connection failed; check Polygon before retrying") from None
        try:
            result = json.loads(raw)
        except ValueError:
            raise UploadError(f"{method}: unexpected non-JSON response") from None
        if not isinstance(result, dict) or result.get("status") != "OK":
            message = result.get("comment", "Unknown error") if isinstance(result, dict) else "Unexpected response"
            raise UploadError(f"{method}: {message}")
        return result.get("result")


class TransientError(UploadError):
    pass


def watch(api, pid, package, log=print, timeout=900, before=None, revision=None):
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        packages = api.call("problem.packages", problemId=pid)
        if package is None:
            fresh = [p for p in packages if p["id"] not in before and p.get("revision") == revision]
            require(len(fresh) <= 1, "Multiple matching builds. Select a package ID with --watch.")
            if fresh:
                package = fresh[0]["id"]
        item = next((p for p in packages if p["id"] == package), None)
        if item:
            state = item["state"]
            if state != previous:
                log(f"Package {package}: {state} {item.get('comment', '')}")
                previous = state
            if state in ("READY", "FAILED"):
                runs = api.call("problem.invocations", problemId=pid, packageId=package)
                for run in runs:
                    log(f"Verification {run['id']}: {run['status']} | violateTag={run.get('violateTag')}")
                    if run.get("violateTag"):
                        details = api.call("problem.invocation", problemId=pid, invocationId=run["id"])
                        log(str(details.get("runs", [])[:20]))
                require(state == "READY" and not any(r.get("violateTag") or r["status"] == "ABORTED" for r in runs), "Package or verification failed.")
                if all(r["status"] == "FINISHED" for r in runs):
                    if not runs:
                        log("No stored verification invocations available.")
                    return bool(runs)
        time.sleep(4)
    raise UploadError(f"Timed out watching problem {pid}, package {package}. Inspect Packages or use --watch.")


LINK_RE = re.compile(r'url="(https://polygon\.codeforces\.com/[A-Za-z0-9]+/[^/"]+/[^/"]+)"')


def problem_link(api, pid):
    """Return the Polygon problem URL (the one Codeforces Gym/mashup accepts).

    The API has no field for it, but problem.xml inside every built package
    carries it. The zip is streamed and reading stops at problem.xml.
    """
    import struct
    import zipfile
    import zlib
    import io
    packages = [p for p in api.call("problem.packages", problemId=pid) if p.get("state") == "READY"]
    require(bool(packages), f"Problem {pid}: chưa có package READY, hãy build trên Polygon trước")
    package = max(packages, key=lambda p: p["id"])
    time.sleep(max(0, 2.0 - (time.monotonic() - getattr(api, "last_request", 0))))
    data = urlencode(signed_parameters("problem.package", {"problemId": pid, "packageId": package["id"], "type": "standard"}, api.key, api.secret)).encode("utf-8")
    req = Request(BASE_URL + "problem.package", data=data, method="POST",
                  headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8", "User-Agent": "PolygonTutorUploader/1.0"})
    api.last_request = time.monotonic()
    try:
        response = urlopen(req, timeout=120)
    except HTTPError as exc:
        raise UploadError(f"problem.package: HTTP {exc.code}") from None
    except (URLError, TimeoutError):
        raise UploadError("problem.package: connection failed") from None
    with response:
        buf = bytearray()
        def need(n):
            while len(buf) < n:
                chunk = response.read(1 << 16)
                if not chunk:
                    raise EOFError
                buf.extend(chunk)
        def found(xml):
            match = LINK_RE.search(xml.decode("utf-8", "replace"))
            require(match is not None, f"Problem {pid}: problem.xml has no url")
            return match.group(1)
        pos = 0
        try:
            while True:
                need(pos + 30)
                head = bytes(buf[pos:pos + 30])
                if head[:4] != b"PK\x03\x04":
                    break
                flags, method = struct.unpack("<HH", head[6:10])
                size, _, name_len, extra_len = struct.unpack("<IIHH", head[18:30])
                if flags & 8:
                    break  # sizes only after the data: fall back to the whole archive
                need(pos + 30 + name_len)
                name = bytes(buf[pos + 30:pos + 30 + name_len]).decode("utf-8", "replace")
                start = pos + 30 + name_len + extra_len
                need(start + size)
                if name == "problem.xml":
                    body = bytes(buf[start:start + size])
                    return found(zlib.decompress(body, -15) if method == 8 else body)
                pos = start + size
        except EOFError:
            pass
        buf.extend(response.read())
    try:
        with zipfile.ZipFile(io.BytesIO(bytes(buf))) as archive:
            return found(archive.read("problem.xml"))
    except (zipfile.BadZipFile, KeyError):
        raise UploadError(f"Problem {pid}: không đọc được problem.xml trong package") from None


def grant_codeforces(api, pid, *, preserve_existing=True):
    """Give Codeforces access without downgrading any existing permission."""
    if preserve_existing:
        entries = api.call("problem.accesses", problemId=pid)
        require(isinstance(entries, list), "Unexpected access list")
        if any(e.get("login") == "codeforces" and e.get("accessType") in ("READ", "WRITE", "OWNER")
               for e in entries):
            return False
    api.call("problem.setAccess", problemId=pid, login="codeforces", accessType="READ")
    return True


def grant_codeforces_all(api, log=print):
    problems = api.call("problems.list")
    require(isinstance(problems, list), "Unexpected problem list")
    owned = [p for p in problems if p.get("accessType") == "OWNER" and not p.get("deleted")]
    changed = existing = failed = 0
    for problem in owned:
        pid = problem["id"]
        try:
            if grant_codeforces(api, pid):
                changed += 1
                log(f"[OK] {problem['name']} ({pid}): codeforces READ")
            else:
                existing += 1
                log(f"[SKIP] {problem['name']} ({pid}): codeforces already has access")
        except UploadError as exc:
            failed += 1
            log(f"[FAILED] {problem['name']} ({pid}): {exc}")
    log(f"Total {len(owned)} owned problems | granted {changed} | already allowed {existing} | failed {failed}")
    return 1 if failed else 0


def upload(api, problem, *, draft=False, build=False, log=print, update=None, wait=False, on_target=None, on_package=None):
    slug = problem["name"]
    plan = score_plan(problem.get("scoring", {}), problem["tests"], problem["script"])
    matches = api.call("problems.list", name=slug)
    require(isinstance(matches, list), "Unexpected problem list")
    if update is None:
        require(not any(p.get("name") == slug for p in matches), f"A problem named {slug} already exists; refusing to overwrite")
        created = api.call("problem.create", name=slug)
        require(isinstance(created, dict) and isinstance(created.get("id"), int), "Problem creation returned no ID; check Polygon before trying again")
        pid = created["id"]
        log(f"Created {slug}: Polygon problem ID {pid}")
    else:
        target = next((p for p in matches if p.get("id") == update and p.get("name") == slug), None)
        require(target and target.get("accessType") in ("WRITE", "OWNER"), "Check target ID, slug and write access.")
        require(not target.get("modified"), "Review and commit your existing Polygon working copy first.")
        pid = update
        api.call("problem.updateWorkingCopy", problemId=pid)
        log(f"Updating {slug}: Polygon problem ID {pid}")

    if on_target:
        on_target(pid)

    def call(method, **kwargs):
        log(f"  {method}" + (f" #{kwargs['testIndex']}" if "testIndex" in kwargs else ""))
        return api.call(method, problemId=pid, **kwargs)

    try:
        call("problem.updateInfo", **problem["limits"])
        call("problem.saveStatement", **problem["statement"])
        call("problem.saveSolution", **problem["solution"], tag="MA", checkExisting=update is None)
        call("problem.saveFile", type="source", **problem["checker"], checkExisting=update is None)
        call("problem.setChecker", checker=problem["checker"]["name"])
        if problem["validator"]:
            call("problem.saveFile", type="source", **problem["validator"], checkExisting=update is None)
            call("problem.setValidator", validator=problem["validator"]["name"])
        call("problem.enablePoints", enable=True)
        groups = problem.get("groups") or []
        if groups:
            call("problem.enableGroups", testset="tests", enable=True)
        for test in plan[:len(problem["tests"])]:
            call("problem.saveTest", **test, checkExisting=update is None)
        for generator in problem["generators"]:
            call("problem.saveFile", type="source", **generator, checkExisting=update is None)
        if problem["script"]:
            call("problem.saveScript", testset="tests", source=problem["script"])
            for test in plan[len(problem["tests"]):]:
                extra = {"testGroup": test["testGroup"]} if "testGroup" in test else {}
                call("problem.saveTest", testset="tests", testIndex=test["testIndex"], testPoints=test["testPoints"], **extra)
        for group in groups:
            call("problem.saveTestGroup", testset="tests", **group)
        if problem["tags"]:
            call("problem.saveTags", tags=",".join(problem["tags"]))
        if not draft:
            result = call("problem.commitChanges", message="Initial upload from Polygon Tutor Uploader")
            if isinstance(result, dict) and (result.get("conflictOccurred") or (not result.get("committed") and result.get("message") != "No changes")):
                raise UploadError(f"Commit did not succeed: {result.get('message', 'unknown reason')}")
        if grant_codeforces(api, pid, preserve_existing=update is not None):
            log("  Manage Access: codeforces READ")
        else:
            log("  Manage Access: codeforces already has access")
        if build:
            if wait or on_package:
                before = {p["id"] for p in call("problem.packages")}
                revision = next(p["revision"] for p in api.call("problems.list", id=pid) if p["id"] == pid)
            result = call("problem.buildPackage", full=True, verify=True)
            log(f"  Build requested: {result}")
            if wait or on_package:
                package = result.get("id") if isinstance(result, dict) else result if type(result) is int else None
                if on_package:
                    on_package(pid, package, before, revision)
                if wait:
                    watch(api, pid, package, log, before=before, revision=revision)
    except UploadError as exc:
        raise UploadError(f"Problem {pid} ({slug}): operation incomplete. Review it in Polygon. {exc}") from None
    return pid


def update_scores(api, problem, *, draft=False, log=print):
    slug = problem["name"]
    log(f"Updating scores: {slug}")
    matches = [p for p in api.call("problems.list", name=slug) if p.get("name") == slug and p.get("accessType") in ("WRITE", "OWNER") and not p.get("deleted")]
    require(len(matches) == 1, f"{slug}: expected exactly one writable existing problem")
    target = matches[0]
    pid = target["id"]
    require(not target.get("modified"), f"{slug}: commit your existing working copy first")
    api.call("problem.updateWorkingCopy", problemId=pid)
    remote = api.call("problem.tests", problemId=pid, testset="tests")
    expected = {t["testIndex"]: t for t in problem["tests"]}
    require(not problem["script"], f"{slug}: score-only update currently requires manual tests")
    require(isinstance(remote, list) and {t["index"] for t in remote} == set(expected), f"{slug}: remote test indices differ from manifest")
    has_subtasks = bool(problem.get("scoring", {}).get("subtasks"))
    if not has_subtasks:
        log("  Uniform scoring: validating test indices and sample flags; retaining all remote inputs")
    for t in remote:
        local = expected[t["index"]]
        require(t.get("useInStatements") == local["testUseInStatements"], f"{slug}: sample flag differs for test {t['index']}")
        if has_subtasks:
            remote_input = base64.b64decode(t["inputBase64"]).decode("utf-8") if t.get("inputBase64") else t.get("input", "")
            remote_input = remote_input.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
            require(remote_input == local["testInput"].rstrip("\n"), f"{slug}: remote test {t['index']} differs from manifest; cannot safely match subtask")
    api.call("problem.enablePoints", problemId=pid, enable=True)
    groups = problem.get("groups") or []
    if groups:
        api.call("problem.enableGroups", problemId=pid, testset="tests", enable=True)
    for i, t in expected.items():
        log(f"  Test {i}/{len(expected)}: {t['testPoints']} points" + (f" (group {t['testGroup']})" if "testGroup" in t else ""))
        extra = {"testGroup": t["testGroup"]} if "testGroup" in t else {}
        api.call("problem.saveTest", problemId=pid, testset="tests", testIndex=i, testPoints=t["testPoints"], **extra)
    for group in groups:
        api.call("problem.saveTestGroup", problemId=pid, testset="tests", **group)
    verified = api.call("problem.tests", problemId=pid, testset="tests", noInputs=True)
    require({t["index"]: Decimal(str(t.get("points", 0))) for t in verified} == {i: Decimal(t["testPoints"]) for i, t in expected.items()}, f"{slug}: score verification failed")
    if not draft:
        result = api.call("problem.commitChanges", problemId=pid, message="Assign per-test scoring")
        require(isinstance(result, dict) and not result.get("conflictOccurred") and (result.get("committed") or result.get("message") == "No changes"), f"{slug}: score commit failed")
    log(f"Updated and verified {slug}: {sum(Decimal(t['testPoints']) for t in expected.values())} points")
    return pid


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Validate and upload original problems using Polygon API. Default: preview only.")
    parser.add_argument("manifests", nargs="*", type=Path, help="One or more problem JSON files")
    parser.add_argument("--update", type=int, metavar="PROBLEM_ID")
    parser.add_argument("--wait", action="store_true", help="Monitor the requested package")
    parser.add_argument("--watch", type=int, nargs=2, metavar=("PROBLEM_ID", "PACKAGE_ID"))
    parser.add_argument("--keep-going", action="store_true", help="Continue batch after a remote error")
    parser.add_argument("--grant-codeforces-all", action="store_true", help="Grant codeforces READ on all existing problems you own")
    parser.add_argument("--upload", action="store_true", help="Actually create new Polygon problems")
    parser.add_argument("--scores-only", action="store_true", help="Update only points on existing problems matched by exact manifest name")
    parser.add_argument("--draft", action="store_true", help="Leave changes in Polygon working copy without committing")
    parser.add_argument("--build", action="store_true", help="Request full verified package after commit")
    args = parser.parse_args()
    if args.scores_only and (not args.upload or args.update or args.watch or args.grant_codeforces_all or args.build):
        parser.error("--scores-only requires --upload and existing-problem manifests; cannot combine with --update, --watch, --grant-codeforces-all or --build")
    if args.update and (len(args.manifests) != 1 or not args.upload):
        parser.error("--update needs one manifest and --upload")
    if args.wait and not (args.upload and args.build):
        parser.error("--wait needs --upload --build")
    if args.grant_codeforces_all and (args.manifests or args.watch or args.upload or args.update or args.draft or args.build or args.wait):
        parser.error("--grant-codeforces-all must be used by itself")
    if not args.manifests and not args.watch and not args.grant_codeforces_all:
        parser.error("Supply manifests, --watch PROBLEM_ID PACKAGE_ID, or --grant-codeforces-all")
    if args.draft and args.build:
        parser.error("--draft and --build cannot be combined")
    try:
        problems = [load_problem(path) for path in args.manifests]
        require(len({p["name"] for p in problems}) == len(problems), "Duplicate problem names in this batch")
        for p in problems:
            print(f"[VALID] {p['name']} | {p['statement']['name']} | {len(p['score_plan'])} tests | {sum(Decimal(t['testPoints']) for t in p['score_plan'])} points | {p['limits']['timeLimit']} ms | {p['limits']['memoryLimit']} MB")
        if not args.upload and not args.watch and not args.grant_codeforces_all:
            print("Preview only: no changes sent to Polygon. Add --upload to create problems.")
            return 0
        from account import credentials
        key, secret = credentials() or (getpass.getpass("Polygon API key: "), getpass.getpass("Polygon API secret: "))
        require(bool(key.strip() and secret.strip()), "API key and secret are required")
        api = Polygon(key.strip(), secret.strip())
        if args.grant_codeforces_all:
            return grant_codeforces_all(api)
        if args.watch:
            watch(api, *args.watch)
            return 0
        failed = []
        for p in problems:
            try:
                pid = update_scores(api, p, draft=args.draft) if args.scores_only else upload(api, p, draft=args.draft, build=args.build, update=args.update, wait=args.wait)
            except UploadError as exc:
                if not args.keep_going:
                    raise
                failed.append(p["name"])
                print(f"[FAILED] {p['name']}: {exc}")
                continue
            print(f"[DONE] {p['name']} | problem ID {pid}")
        print("Open https://polygon.codeforces.com/ and check your Problems list.")
        if failed:
            print("Failed problems: " + ", ".join(failed))
            return 1
        if args.build and not args.wait:
            print("Package building is asynchronous. Check package and verification verdicts in Polygon.")
        return 0
    except (UploadError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted. Check Polygon before repeating an upload.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
