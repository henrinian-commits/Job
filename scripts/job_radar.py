#!/usr/bin/env python3
"""Unattended Job Radar: verify live ATS vacancies and conservatively update jobs.json.

Only public, directly verified advertisements are published. Search/RSS results
are leads, never proof of an open or eligible position. No COS or LLM token needed.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
JOBS_PATH = ROOT / "jobs.json"
TODAY = dt.datetime.now(ZoneInfo("Asia/Seoul")).date()
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JobRadar/1.0; public-careers-monitor)", "Accept": "application/json,text/html,application/xml,*/*"}
WORKDAY = {
    "KLA": ("https://kla.wd1.myworkdayjobs.com", "kla", "Search"),
    "Onto Innovation": ("https://onto.wd1.myworkdayjobs.com", "onto", "ONTO_Careers"),
}
TI_IDS = (25014144, 25014130)
IP_COMPANIES = (
    "LG에너지솔루션", "LG화학", "LG전자", "LG이노텍", "LG디스플레이",
    "삼성전자", "삼성SDI", "삼성전기", "삼성디스플레이",
    "SK하이닉스", "SK온", "SK이노베이션",
    "현대자동차", "기아", "현대모비스", "한화에어로스페이스",
    "한화시스템", "포스코", "네이버", "카카오", "LS ELECTRIC",
)
FIELD_TERMS = re.compile(r"field|customer support|service engineer|product install|installation engineer|applications? engineer|technical sales|fae|fse|verification|fpga|rtl|digital logic|patent|licens|intellectual property|지식재산|특허", re.I)
NO_TALENT_POOL = re.compile(r"talent pool|talent community|인재\s*(db|pool|풀|등록)|candidate pool|general application", re.I)
LOCATION_KOREA = re.compile(r"korea|seoul|hwaseong|hwasung|pyeongtaek|yongin|incheon|gyeonggi|icheon|seongnam|gangnam|songpa|south korea|한국|서울|경기|인천|평택|화성|용인|이천|성남", re.I)
OUTSIDE_PRIORITY = re.compile(r"cheonan|chungju|cheongju|gumi|busan|daejeon|대전|청주|천안|충주|구미|부산", re.I)


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str):
        self.parts.append(data)


def plain(markup: str | None) -> str:
    p = TextExtractor()
    p.feed(markup or "")
    return re.sub(r"\s+", " ", html.unescape(" ".join(p.parts))).strip()


def get(url: str, *, payload: dict | None = None, timeout: int = 17) -> tuple[str, int]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={**HEADERS, **({"Content-Type": "application/json"} if payload is not None else {})},
        method="POST" if payload is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.read(4_000_000).decode("utf-8", errors="replace"), response.status
    except urllib.error.HTTPError as e:
        return "", e.code


def json_get(url: str, *, payload: dict | None = None) -> tuple[dict, int]:
    body, status = get(url, payload=payload)
    if status != 200:
        return {}, status
    try:
        data = json.loads(body)
        return data if isinstance(data, dict) else {}, status
    except ValueError:
        raise RuntimeError(f"Non-JSON response from {urllib.parse.urlparse(url).hostname}")


def normal_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def dedup_key(item: dict) -> tuple[str, str, str]:
    return (str(item["company"]).strip().lower(), str(item["title"]).strip().lower(), normal_url(item["url"]))


def workday_req_id(url: str) -> str | None:
    match = re.search(r"_(\d{6,8})(?:-\d+)?/?$", urllib.parse.urlsplit(url).path)
    return match.group(1) if match else None


def posted_day(raw: str | None) -> str | None:
    if not raw:
        return None
    value = str(raw)[:10]
    return value if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None


def filter_experience(company: str, title: str, description: str) -> tuple[bool, str, int]:
    """Fail closed: only positive evidence of 0-year/graduate eligibility can be high-scored."""
    t = plain(description)
    lower = t.lower()
    if NO_TALENT_POOL.search(title + " " + t[:300]):
        return False, "talent-pool posting", 0
    if "previous experience on kla equipment required" in lower:
        return False, "prior KLA equipment experience required", 0
    if "must have" in lower and re.search(r"must have.{0,80}(?:[3-9]|\d\d)\+? years", lower):
        return False, "mandatory related experience", 0

    min_text = lower.split("minimum qualifications")[-1][:800] if "minimum qualifications" in lower else ""
    if min_text and re.search(r"(?:[3-9]|\d\d)\s*(?:\+|to\s*\d+)?\s*years?\s+(?:of\s+)?(?:related\s+)?work\s+experience", min_text):
        return False, "3+ years in minimum qualifications", 0
    if "bachelor's level degree and 0 years" in lower or re.search(r"\b(?:bs|bsc)\s+ncg\s*[~\-]\s*\d+y\b", lower):
        return True, "관련 학사 · 신입/0년 경력 지원 가능(공식 최소 자격)", 96 if "customer support" in title.lower() else 92
    if re.search(r"\bnew college graduate\b|\bstrong new graduates\b|\bentry.level\b|\bnew grad\b", lower):
        return True, "신입 지원 명시", 90
    if company == "KLA" and "bachelor" in lower and re.search(r"\b1\s*(?:-|~|to)\s*3\s*years?\b.{0,100}\bpreferred", lower):
        return True, "학사 · 1~3년 관련 경력 우대(필수 아님)", 88
    if company == "Onto Innovation" and re.search(r"field service engineer 1|applications? engineer", title, re.I):
        if "bachelor" in lower and ("preferred" in lower and "experience" in lower):
            if not re.search(r"(?:minimum|required|must have).{0,110}[2-9]\+?\s*years", lower):
                return True, "공학 학사 · 실무 경험은 우대(공식 공고)", 88
    return False, "no affirmative evidence of junior eligibility", 0


def category_for(title: str) -> str:
    if re.search(r"patent|ip manager|intellectual property|licens|지식재산|특허", title, re.I):
        return "기업 IP"
    if re.search(r"fpga|rtl|digital logic|verification|design verification", title, re.I):
        return "FPGA/RTL/Verification"
    if re.search(r"technical sales|sales engineer", title, re.I):
        return "반도체 Technical Sales"
    if re.search(r"field applications?|applications? engineer|\bfae\b", title, re.I):
        return "반도체 FAE"
    if re.search(r"field|customer support|service|installation|product install", title, re.I):
        return "반도체 FSE"
    return "반도체 FAE"


def location_score_penalty(location: str) -> int:
    return 12 if OUTSIDE_PRIORITY.search(location) else 0


def template(company: str, title: str, url: str, category: str, location: str, experience: str,
             score: int, reason: str, posted: str | None, source: str, *, remote: bool = False,
             deadline: str = "미공개", employment: str = "정규직") -> dict:
    salary, salary_type, confidence, salary_basis, sources = "정보 부족", "unknown", "low", "공고에 급여가 공개되지 않았고 해당 신입 직무에 대한 교차 검증된 급여 표본이 부족함.", []
    if company == "KLA":
        salary, salary_type, confidence = "추정 6,000~8,000만원 (연간 보상)", "estimated", "medium"
        salary_basis = "KLA-Tencor Korea 신규입사자 평균 8,344만원(신입 초봉 아님), Levels.fyi 국내 P2 HW 엔지니어 7,629만원, Glassdoor 한국 FSE 전체 중앙 약 5,450만원을 참고한 넓은 추정. 해당 오퍼 확인 아님."
        sources = [
            {"name": "인크루트 KLA-Tencor Korea", "url": "https://www.incruit.com/company/10133941/salary", "note": "신규입사자 전체 평균 8,344만원(신입 초봉 아님)"},
            {"name": "Levels.fyi KLA Korea", "url": "https://www.levels.fyi/companies/kla/salaries/hardware-engineer/locations/korea-south", "note": "하드웨어 P2, 서비스 직무와 다름"},
            {"name": "Glassdoor 한국 FSE", "url": "https://www.glassdoor.com/Salaries/south-korea-field-service-engineer-fse-salary-SRCH_IL.0%2C11_IN135_KO12%2C38.htm", "note": "회사와 경력 혼합"},
        ]
    if company == "Texas Instruments":
        salary, salary_type, confidence = "추정 5,000~6,500만원 (신입 연간 보상)", "estimated", "low"
        salary_basis = "인크루트 2026 대졸초임 6,540만원과 자소설닷컴 약 4,960만원의 출처별 차이를 고려한 보수 추정. 실제 프로그램 오퍼와 차이 가능."
        sources = [
            {"name": "인크루트 TI Korea", "url": "https://www.incruit.com/company/1327393/salary", "note": "2026 대졸초임 추정 6,540만원"},
            {"name": "자소설닷컴 TI Korea", "url": "https://jasoseol.com/intern/102689", "note": "신입 약 4,960만원, 확인 시기와 직무 불일치 가능"},
        ]
    return {
        "id": re.sub(r"[^a-z0-9]+", "-", f"{company} {title}".lower()).strip("-")[:80] + "-" + (workday_req_id(url) or re.search(r"\d{5,}", url).group(0) if re.search(r"\d{5,}", url) else "live"),
        "company": company, "title": title, "category": category, "location": location,
        "employment": employment, "experience": experience, "salary": salary,
        "deadline": deadline, "postedAt": posted, "remote": remote, "score": score,
        "reason": reason, "source": source, "url": url, "collectedAt": TODAY.isoformat(),
        "salaryType": salary_type, "salaryConfidence": confidence,
        "salaryBasis": salary_basis, "salarySources": sources,
    }


def workday_company(company: str, info: tuple[str, str, str], report: list[str]) -> tuple[list[dict], set[str]]:
    root, tenant, board = info
    endpoint = f"{root}/wday/cxs/{tenant}/{board}"
    raw = []
    offset = 0
    total = 1
    while offset < total and offset < 220:
        data, status = json_get(endpoint + "/jobs", payload={"limit": 20, "offset": offset, "searchText": "Korea", "appliedFacets": {}})
        if status != 200 or "jobPostings" not in data:
            raise RuntimeError(f"{company} official Workday search HTTP {status}")
        total = min(int(data.get("total", 0)), 220)
        page = data["jobPostings"]
        raw.extend(page)
        if not page:
            break
        offset += len(page)
    live_ids = {workday_req_id(p.get("externalPath", "")) for p in raw}
    candidates = [p for p in raw if FIELD_TERMS.search(p.get("title", "")) and not NO_TALENT_POOL.search(p.get("title", ""))]
    report.append(f"{company}: official live search {len(raw)} positions / {len(candidates)} relevant titles")
    out = []
    for p in candidates[:65]:
        external = p.get("externalPath", "")
        data, status = json_get(endpoint + external)
        if status != 200 or "jobPostingInfo" not in data:
            continue
        job = data["jobPostingInfo"]
        title = plain(job.get("title", p.get("title", "")))
        loc = plain(job.get("location", p.get("locationsText", "")))
        if not LOCATION_KOREA.search(loc) and not LOCATION_KOREA.search(external):
            continue
        description = job.get("jobDescription", "")
        eligible, exp, base_score = filter_experience(company, title, description)
        if not eligible:
            continue
        if job.get("endDate") and posted_day(job["endDate"]) and posted_day(job["endDate"]) < TODAY.isoformat():
            continue
        score = max(0, base_score - location_score_penalty(loc))
        url = f"{root}/en-US/{board}{external}"
        out.append(template(company, title, url, category_for(title), loc, exp, score,
                            "공식 Workday 채용 목록과 상세 자격을 모두 확인. 전기전자 전공으로 신입 지원 근거가 있고 관련 기술지원·엔지니어 경력을 쌓을 수 있음. 급여는 개별 오퍼가 아닌 참고값.",
                            posted_day(job.get("startDate")), f"{company} 공식 Careers"))
    return out, {v for v in live_ids if v}


def greenhouse_agency(report: list[str]) -> tuple[list[dict], set[int]]:
    data, status = json_get("https://boards-api.greenhouse.io/v1/boards/agency/jobs")
    if status != 200 or "jobs" not in data:
        raise RuntimeError(f"Meridial Greenhouse API HTTP {status}")
    seen = {int(j["id"]) for j in data["jobs"]}
    selected = [j for j in data["jobs"] if re.search(r"korean", j.get("title", ""), re.I)
                and re.search(r"STEM|engineering|electronic|technical|AI trainer", j.get("title", ""), re.I)
                and re.search(r"South Korea|Remote|Worldwide|Global", j.get("location", {}).get("name", ""), re.I)]
    report.append(f"Meridial: official Greenhouse {len(data['jobs'])} live positions / {len(selected)} relevant Korean STEM posts")
    out = []
    for job in selected[:15]:
        detail, code = json_get(f"https://boards-api.greenhouse.io/v1/boards/agency/jobs/{job['id']}?content=true")
        if code != 200 or not detail.get("content"):
            continue
        title = plain(detail.get("title", job["title"]))
        desc = plain(detail.get("content"))
        if not re.search(r"STEM|engineering|electrical|technical|science", title + " " + desc, re.I):
            continue
        score = 82 if "STEM Specialist" in title else 72
        url = detail.get("absolute_url", job.get("absolute_url", ""))
        row = template("Meridial", title, url, "AI Trainer/Evaluator", "대한민국 원격", "한국어 능력 · STEM 전문성 (필수 관련 경력 연차 미표기)", score,
                       "전기전자 전공과 한국어 능력을 활용하는 AI 모델 평가·학습 프리랜서 프로젝트. 실제 배정량·계약 지속 기간은 보장되지 않음.",
                       None, "Meridial 공식 Greenhouse", remote=True, employment="프리랜서/프로젝트 계약")
        # The published salary range is job-specific; never copy the STEM rate to other roles.
        if re.search(r"STEM Specialist", title, re.I) and re.search(r"\$?\s*8\s*(?:to|[-–~])\s*\$?\s*65", desc, re.I):
            row.update(salary="시급 USD 8~65 (공고 명시)", salaryType="listed", salaryConfidence="high",
                       salaryBasis="Meridial 공식 Greenhouse 원문에 USD 8~65 시급 명시. 실제 적용 구간/업무량 미보장.",
                       salarySources=[{"name":"Meridial 공식 Greenhouse","url":url,"note":"시급 USD 8~65 명시"}])
        out.append(row)
    return out, seen


def texas_instruments(report: list[str]) -> tuple[list[dict], set[int]]:
    out, live = [], set()
    for job_id in TI_IDS:
        params = urllib.parse.quote(f"ById;siteNumber=CX,Id={job_id}", safe="")
        url_api = f"https://edbz.fa.us2.oraclecloud.com/hcmRestApi/resources/11.13.18.05/recruitingCEJobRequisitionDetails?finder={params}"
        data, status = json_get(url_api)
        if status != 200 or not data.get("items"):
            report.append(f"TI {job_id}: detail unavailable (HTTP {status})")
            continue
        item = data["items"][0]
        end = item.get("ExternalPostedEndDate")
        if end and dt.datetime.fromisoformat(end.replace("Z", "+00:00")) < dt.datetime.now(dt.timezone.utc):
            report.append(f"TI {job_id}: application deadline passed ({end})")
            continue
        title = plain(item.get("Title", ""))
        if not re.search(r"Application|Technical Sales", title, re.I):
            continue
        live.add(job_id)
        category = "반도체 FAE"
        if "technical sales" in title.lower():
            category = "반도체 Technical Sales"
        closing = dt.datetime.fromisoformat(end.replace("Z", "+00:00")).astimezone(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M KST") if end else "미공개"
        url = f"https://careers.ti.com/en/sites/CX/job/{job_id}"
        score = 94 if category == "반도체 FAE" else 88
        item_text = plain((item.get("ExternalQualificationsStr") or "") + (item.get("ExternalDescriptionStr") or ""))
        # Campus 2027 application: posting carries no required prior experience; applicant graduation rules remain subject to employer screening.
        if not re.search(r"bachelor|electrical|engineering|학사|전기|전자", item_text, re.I):
            continue
        out.append(template("Texas Instruments", title, url, category, "서울 강남", "공식 Campus/Recent College Graduate 채용 · 특정 졸업연도 제한은 원문에 명시되지 않음",
                            score, "공식 TI 신입 FAST 순환과정 모집. 전기전자 학사 전공과 직결되며 직무경력 필수 연차 없음. 기존 졸업자의 실질 서류 적합성은 확인 필요.",
                            posted_day(item.get("ExternalPostedStartDate")), "Texas Instruments 공식 Careers", deadline=closing))
    report.append(f"Texas Instruments: {len(live)} open officially verified campus roles")
    return out, live


def teradyne_seed(report: list[str]) -> tuple[list[dict], set[str]]:
    """Verify the two known genuinely junior Teradyne requisitions from official HTML."""
    mapping = [
        ("1408075800", "Service Engineer (GCS)", "반도체 FSE", 91),
        ("1390102500", "Field Application Engineer (반도체 메모리)", "반도체 FAE", 94),
    ]
    out, live = [], set()
    for req, title, category, score in mapping:
        url = f"https://jobs.teradyne.com/Teradyne/job/Seoul-{'Service-Engineer' if req == '1408075800' else 'Field-Application-Engineer'}/{req}/"
        body, status = get(url)
        text = plain(body)
        if status != 200 or not re.search(r"Apply now", text, re.I):
            report.append(f"Teradyne {req}: not confirmed open (HTTP {status})")
            continue
        valid = re.search(r'itemprop="validThrough"\s+content="([^"]+)', body)
        if valid:
            try:
                if dt.datetime.strptime(valid.group(1), "%a %b %d %H:%M:%S %Z %Y").date() < TODAY:
                    continue
            except ValueError:
                pass
        posted = re.search(r'itemprop="datePosted"\s+content="[A-Za-z]{3}\s+([A-Za-z]{3})\s+(\d+)\s+[^>]*?(\d{4})"', body)
        date = None
        if posted:
            try:
                date = dt.datetime.strptime(f"{posted.group(1)} {posted.group(2)} {posted.group(3)}", "%b %d %Y").date().isoformat()
            except ValueError:
                pass
        live.add(req)
        out.append(template("Teradyne Korea", title, url, category, "서울", "전기전자 관련 전문학사/학사 · 장비 실무경력 우대/신입 지원 가능", score,
                            "Teradyne 공식 페이지 Apply now 확인. 전기전자 전공과 장비/메모리 테스트 기술지원 분야에 직접 연결. 신입/경력 조건은 공고 확인 권장.",
                            date, "Teradyne 공식 Careers"))
    report.append(f"Teradyne: {len(live)}/{len(mapping)} tracked official junior roles open")
    return out, live


def ip_daily_queries(report: list[str]) -> None:
    """Separate daily IP search across major Korean companies; never publish RSS snippets."""
    confirmed_results = 0
    successful = 0
    for name in IP_COMPANIES:
        query = f'"{name}" (특허 OR 지식재산 OR IP OR Patent) (채용 OR Careers)'
        rss = "https://www.bing.com/search?format=rss&q=" + urllib.parse.quote(query)
        try:
            raw, status = get(rss, timeout=10)
            if status != 200:
                continue
            root = ET.fromstring(raw)
            successful += 1
            links = [item.findtext("link") or "" for item in root.findall(".//item")]
            # Search index can retain closed positions; this is discovery telemetry only.
            confirmed_results += sum(bool(re.search(r"careers\.lg\.com|skcareers\.com|samsungcareers\.com|hanwhain\.com|careers\.mobis\.com", link, re.I)) for link in links)
        except (ValueError, ET.ParseError, OSError, TimeoutError):
            continue
    report.append(f"기업 IP 분리 검색: {successful}/{len(IP_COMPANIES)} company RSS searches succeeded; {confirmed_results} official link leads (unverified leads NOT added)")


def job_id_from_url(item: dict) -> str | None:
    company, url = item.get("company", ""), item.get("url", "")
    if company in WORKDAY:
        return workday_req_id(url)
    if company == "Teradyne Korea":
        m = re.search(r"/(\d{8,11})/?$", url)
        return m.group(1) if m else None
    if company == "Texas Instruments":
        m = re.search(r"/(\d{8})/?$", url)
        return m.group(1) if m else None
    if company == "Meridial":
        m = re.search(r"/(\d{8,11})/?$", url)
        return m.group(1) if m else None
    return None


def candidate_key(item: dict) -> tuple[str, str]:
    job_id = job_id_from_url(item)
    return (item.get("company", "").casefold(), job_id or normal_url(item.get("url", "")))


def apply_changes(current: list[dict], incoming: list[dict], live_ids: dict[str, set], healthy: set[str], report: list[str]) -> tuple[list[dict], list[dict], int]:
    kept = []
    removed = 0
    index = {candidate_key(j): j for j in current}
    today_str = TODAY.isoformat()
    for old in current:
        company = old.get("company", "")
        deadline = str(old.get("deadline", ""))
        match = re.search(r"\d{4}-\d{2}-\d{2}", deadline)
        if match and match.group() < today_str:
            removed += 1
            report.append(f"CLOSED deadline: {company} {old.get('title')}")
            continue
        req = job_id_from_url(old)
        if company in healthy and req and req not in live_ids.get(company, set()):
            # Only remove when an authoritative live vacancy list was successfully fetched.
            removed += 1
            report.append(f"CLOSED official live registry: {company} {old.get('title')} {req}")
            continue
        kept.append(old)

    original_by_key = {candidate_key(j): j for j in kept}
    new_rows = []
    # Prevent many equivalent requisitions from filling the dashboard.
    seen_role_location: set[tuple[str, str, str]] = set()
    for j in sorted(incoming, key=lambda x: (-int(x["score"]), x.get("postedAt") or ""), reverse=False):
        if j.get("score", 0) < 80:
            continue
        key = candidate_key(j)
        old = original_by_key.get(key)
        if old:
            # Preserve curated scoring, first collected date, salary evidence and applicant notes.
            if not old.get("postedAt") and j.get("postedAt"):
                old["postedAt"] = j["postedAt"]
            if old.get("deadline", "미공개") == "미공개" and j.get("deadline", "미공개") != "미공개":
                old["deadline"] = j["deadline"]
            continue
        dup = (j["company"].casefold(), j["title"].casefold(), j["location"].casefold())
        if dup in seen_role_location:
            continue
        if any((old["company"].casefold(), old["title"].casefold(), old["location"].casefold()) == dup for old in kept):
            continue
        if dedup_key(j) in {dedup_key(x) for x in kept + new_rows}:
            continue
        seen_role_location.add(dup)
        kept.append(j)
        new_rows.append(j)
    report.append(f"Changes: +{len(new_rows)} new, -{removed} closed, {len(kept)} active total")
    return kept, new_rows, removed


def run(write: bool, skip_ip: bool) -> int:
    state = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
    current = state["jobs"]
    report: list[str] = [f"Job Radar {TODAY.isoformat()} official-source run"]
    incoming = []
    live: dict[str, set] = {}
    healthy: set[str] = set()
    for company, info in WORKDAY.items():
        try:
            rows, ids = workday_company(company, info, report)
            incoming.extend(rows)
            live[company] = ids
            healthy.add(company)
        except Exception as e:
            report.append(f"WARNING {company} source temporarily unavailable: {e}")
    for company, provider in (("Meridial", greenhouse_agency), ("Teradyne Korea", teradyne_seed), ("Texas Instruments", texas_instruments)):
        try:
            rows, ids = provider(report)
            incoming.extend(rows)
            live[company] = {str(i) for i in ids}
            # Greenhouse returns the entire board listing. Teradyne/TI tracked subset is NOT exhaustive.
            if company == "Meridial":
                healthy.add(company)
        except Exception as e:
            report.append(f"WARNING {company} source temporarily unavailable: {e}")

    if not skip_ip:
        ip_daily_queries(report)
    if not healthy:
        print("\n".join(report), file=sys.stderr)
        raise RuntimeError("No authoritative broad official board available; refusing to overwrite jobs.json")

    after, newly_added, removed = apply_changes(current, incoming, live, healthy, report)
    # Stable no-op when nothing material has changed, including failed transient sources.
    if after != current and write:
        state["jobs"] = after
        state["updatedAt"] = dt.datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
        JOBS_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        "date": TODAY.isoformat(), "total": len(after), "new": len(newly_added), "removed": removed,
        "newHigh": [{"company": r["company"], "title": r["title"], "score": r["score"], "url": r["url"], "salary": r["salary"]} for r in newly_added if r["score"] >= 80],
        "warnings": [x for x in report if x.startswith("WARNING")], "report": report,
    }
    output_path = os.environ.get("JOB_RADAR_REPORT")
    if output_path:
        Path(output_path).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n".join(report))
    for row in summary["newHigh"]:
        print(f"NEW {row['score']} {row['company']} | {row['title']} | {row['url']}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="Update jobs.json when verified changes exist")
    parser.add_argument("--skip-ip", action="store_true", help="Skip RSS discovery during local smoke tests")
    arguments = parser.parse_args()
    try:
        sys.exit(run(arguments.write, arguments.skip_ip))
    except Exception as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
