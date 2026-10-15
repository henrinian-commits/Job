#!/usr/bin/env python3
"""Validate the JSON schema, create Action summary and optionally report new high scores."""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import urllib.request

from job_radar import JOBS_PATH, normal_url


FIELDS = {"id", "company", "title", "category", "location", "employment", "experience",
          "salary", "deadline", "postedAt", "remote", "score", "reason", "source", "url",
          "collectedAt", "salaryType", "salaryConfidence", "salaryBasis", "salarySources"}


def validate():
    data = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
    assert isinstance(data.get("jobs"), list), "jobs must be a list"
    assert data.get("updatedAt"), "missing updatedAt"
    seen_ids = set()
    seen_keys = set()
    for item in data["jobs"]:
        missing = FIELDS.difference(item)
        assert not missing, f"{item.get('id')}: missing {sorted(missing)}"
        assert isinstance(item["score"], int) and 0 <= item["score"] <= 100, item["id"]
        assert isinstance(item["remote"], bool), item["id"]
        assert item["salaryType"] in ("listed", "estimated", "unknown"), item["id"]
        assert item["salaryConfidence"] in ("high", "medium", "low"), item["id"]
        assert isinstance(item["salarySources"], list), item["id"]
        if item.get("postedAt") is not None:
            dt.date.fromisoformat(item["postedAt"])
        dt.date.fromisoformat(item["collectedAt"])
        assert item["id"] not in seen_ids, f"duplicate id {item['id']}"
        seen_ids.add(item["id"])
        key = (item["company"].casefold(), item["title"].casefold(), normal_url(item["url"]))
        assert key not in seen_keys, f"duplicate company-title-URL {key}"
        seen_keys.add(key)
        assert item["url"].startswith("https://"), item["id"]
        if item["salaryType"] == "listed":
            assert item["salarySources"] and item["salaryConfidence"] == "high", item["id"]
        if (item["salaryType"] == "unknown"):
            assert "정보 부족" in item["salary"], item["id"]
    return data


def notify_report(report: dict) -> None:
    new = report.get("newHigh", [])
    summary = "## Job Radar server refresh — " + report.get("date", "") + "\n\n"
    summary += f"Active: {report.get('total', 0)} · Added: {report.get('new', 0)} · Removed: {report.get('removed', 0)}\n\n"
    if new:
        summary += "### Newly confirmed, score ≥80\n\n"
        for r in new:
            summary += f"- **{r['score']}** [{r['company']} — {r['title']}]({r['url']}) · {r['salary']}\n"
    else:
        summary += "No new opening scored 80 or higher.\n"
    warnings = report.get("warnings", [])
    if warnings:
        summary += "\n### Source warnings\n\n" + "\n".join("- " + w for w in warnings) + "\n"
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(summary)
    print(summary)
    if not new or not os.getenv("GH_TOKEN") or not os.getenv("GH_REPOSITORY"):
        return
    repo = os.environ["GH_REPOSITORY"]
    # The single issue is a user-visible notification for new high-scoring openings.
    payload = {"title": f"Job Radar 신규 공고 {len(new)}건 ({report['date']})", "body": summary}
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json", "User-Agent": "job-radar-scheduler"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        created = json.load(resp)
        print("High-score notification issue:", created.get("html_url", "created"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--notify", action="store_true")
    args = parser.parse_args()
    if args.validate or not args.summary:
        data = validate()
        print(f"VALIDATED {len(data['jobs'])} jobs")
    if args.summary:
        path = os.getenv("JOB_RADAR_REPORT", "")
        if not path or not Path(path).is_file():
            raise RuntimeError("Collector did not write a run report")
        report = json.loads(Path(path).read_text(encoding="utf-8"))
        notify_report(report if args.notify else {**report, "newHigh": []})


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("Job Radar post-run error:", e, file=sys.stderr)
        raise
