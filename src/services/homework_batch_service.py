"""Asynchronous batch GitHub homework checker and comparative LLM reviewer (Feature 5)."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import statistics
import uuid
from typing import Any

import httpx

from src.events import EventBus
from src.models import BatchHomeworkJob, RepoCheckResult, ServiceError, utc_now_iso
from src.services.llm_client import LLMProvider, strip_json_fences
from src.services.roster_service import RosterService
from src.storage.sqlite_store import SQLiteStore

GITHUB_URL_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+)(?:/(?:tree|blob)/([^/\s]+)/([^\s#?]+))?",
    re.IGNORECASE,
)


class HomeworkBatchService:
    """Ingests student repo lists, runs automated health checks, and generates comparative class reviews."""

    REVIEW_SYSTEM_PROMPT = (
        "You are reviewing one student's software engineering repository against a rubric AND an anonymized "
        "profile of the rest of the class. Never quote or name other students. Be specific, concise, and constructive. "
        'Return ONLY JSON with keys: "review_summary" (2-3 sentences), '
        '"strengths" (2-3 bullets), "gaps" (2-3 bullets), '
        '"class_comparison" (1 short paragraph comparing completeness/structure against the class).'
    )

    def __init__(
        self,
        store: SQLiteStore,
        llm: LLMProvider,
        bus: EventBus,
        github_token: str = "",
    ) -> None:
        self.store = store
        self.llm = llm
        self.bus = bus
        self.github_token = github_token.strip()
        self._tasks: set[asyncio.Task[Any]] = set()

    @staticmethod
    def parse_github_url(url: str) -> tuple[str, str, str | None, str | None] | None:
        """Normalize messy GitHub URLs (spaces, .git, /tree/branch, /blob/branch/file).

        Returns (owner, repo, branch_hint, file_hint) or None.
        """
        m = GITHUB_URL_RE.search((url or "").strip())
        if not m:
            return None
        owner = m.group(1).strip()
        repo = m.group(2).strip()
        if repo.endswith(".git"):
            repo = repo[:-4]
        branch_hint = m.group(3)
        file_hint = m.group(4)
        return owner, repo, branch_hint, file_hint

    @staticmethod
    def parse_submissions_input(raw_text: str) -> list[dict[str, str]]:
        """Parse Boaz's Ex1 CSV/Google-Sheet export OR plain newline-separated GitHub links."""
        cleaned = raw_text.lstrip("\ufeff").strip()
        if not cleaned:
            return []

        first_line = cleaned.splitlines()[0]
        delimiter = "\t" if "\t" in first_line and "," not in first_line else ","
        if delimiter in first_line and ("github" in cleaned.lower() or "email" in first_line.lower() or "timestamp" in first_line.lower()):
            reader = csv.DictReader(io.StringIO(cleaned), delimiter=delimiter)
            if reader.fieldnames:
                headers = list(reader.fieldnames)
                email_col = next((h for h in headers if "email" in h.lower() or "דוא" in h), None)
                repo_col = next(
                    (h for h in headers if "github" in h.lower() or "repo" in h.lower() or "link" in h.lower()),
                    None,
                )
                extra_col = next((h for h in headers if "additional" in h.lower() or "material" in h.lower()), None)
                items: list[dict[str, str]] = []
                for idx, row in enumerate(reader):
                    raw_repo = row.get(repo_col) if repo_col else ""
                    repo_url = raw_repo if isinstance(raw_repo, str) else ""
                    if not repo_url.strip():
                        # Fallback: scan string values (and overflow list columns from extra commas) for a GitHub URL
                        flat_vals: list[str] = []
                        for v in row.values():
                            if isinstance(v, str):
                                flat_vals.append(v)
                            elif isinstance(v, list):
                                flat_vals.extend(str(item) for item in v if item)
                        repo_url = next((v for v in flat_vals if "github.com" in v.lower()), "")
                    raw_email = row.get(email_col) if email_col else ""
                    email = (raw_email if isinstance(raw_email, str) and raw_email.strip() else f"student-{idx + 1}@unknown").strip().lower()
                    raw_extra = row.get(extra_col) if extra_col else ""
                    extra = (raw_extra if isinstance(raw_extra, str) else "").strip()
                    if repo_url.strip():
                        items.append({"email": email, "repo_url": repo_url.strip(), "extra_materials": extra})
                if items:
                    return items

        # Fallback: plain lines ("email,url" or "url")
        rows: list[dict[str, str]] = []
        for idx, line in enumerate(cleaned.splitlines()):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "," in line and "github.com" in line.lower():
                left, right = [x.strip() for x in line.split(",", 1)]
                if "github.com" in right.lower():
                    rows.append({"email": left.lower(), "repo_url": right, "extra_materials": ""})
                    continue
            rows.append({"email": f"student-{idx + 1}@unknown", "repo_url": line, "extra_materials": ""})
        return rows

    async def load_from_google_sheet_url(self, sheet_url: str) -> list[dict[str, str]]:
        export_url = RosterService.build_google_sheet_csv_url(sheet_url)
        async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
            resp = await client.get(export_url)
            resp.raise_for_status()
            return self.parse_submissions_input(resp.content.decode("utf-8-sig"))

    async def _inspect_repo(
        self, client: httpx.AsyncClient, index: int, sub: dict[str, str]
    ) -> tuple[RepoCheckResult, str]:
        parsed = self.parse_github_url(sub["repo_url"])
        extra = sub.get("extra_materials", "")
        if not parsed:
            return (
                RepoCheckResult(
                    index=index,
                    email=sub["email"],
                    repo_url=sub["repo_url"],
                    extra_materials=extra,
                    card="red",
                    card_reason="Invalid or non-GitHub URL.",
                    review_summary="Submission link could not be parsed as a GitHub repository.",
                ),
                "",
            )

        owner, repo, branch_hint, file_hint = parsed
        headers = {"User-Agent": "I2SE-Ex2-Homework-Reviewer"}
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"

        page_url = f"https://github.com/{owner}/{repo}"
        page_resp = None
        last_net_err = ""
        for _ in range(2):
            try:
                page_resp = await client.get(page_url, headers=headers)
                break
            except Exception as exc:
                last_net_err = f"{type(exc).__name__}: {exc}".strip(": ")
                await asyncio.sleep(0.5)
        if page_resp is None:
            return (
                RepoCheckResult(
                    index=index,
                    email=sub["email"],
                    repo_url=page_url,
                    owner=owner,
                    repo=repo,
                    extra_materials=extra,
                    card="red",
                    card_reason=f"Network error reaching repository ({last_net_err}).",
                ),
                "",
            )

        if page_resp.status_code != 200:
            return (
                RepoCheckResult(
                    index=index,
                    email=sub["email"],
                    repo_url=page_url,
                    owner=owner,
                    repo=repo,
                    reachable=False,
                    http_status=page_resp.status_code,
                    extra_materials=extra,
                    card="red",
                    card_reason=f"Repository private or missing (HTTP {page_resp.status_code}).",
                    review_summary="Repository is unreachable (private or 404). Make it public before grading.",
                ),
                "",
            )

        html = page_resp.text.lower()
        has_tests = any(tok in html for tok in ('"tests"', '"test"', "pytest", "unittest", "junit"))
        has_docs = any(tok in html for tok in ('"docs"', "documentation", "architecture", "srs"))

        branches = [branch_hint] if branch_hint else ["HEAD", "main", "master"]
        candidates = ["README.md", "readme.md", "Readme.md"]
        if file_hint and file_hint.lower().endswith(".md") and file_hint not in candidates:
            candidates.append(file_hint)

        readme_text = ""
        for br in branches:
            for fname in candidates:
                raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{br}/{fname}"
                try:
                    r_resp = await client.get(raw_url, headers=headers)
                    if r_resp.status_code == 200 and len(r_resp.text.strip()) > 0:
                        readme_text = r_resp.text.strip()
                        break
                except Exception:
                    continue
            if readme_text:
                break

        readme_len = len(readme_text)
        has_readme = readme_len > 0
        if not has_readme:
            card, reason = "yellow", "No README.md found at repository root."
        elif readme_len < 120:
            card, reason = "yellow", f"README is very brief ({readme_len} chars)."
        else:
            card, reason = "green", f"Public repo with README ({readme_len} chars)."

        empty_extra = {"", ".", "-", "/", "no", "none", "nop", "n/a", "na", "אין"}
        cleaned_extra = extra.strip()
        if cleaned_extra.lower() in empty_extra:
            cleaned_extra = ""
        has_video_link = bool(cleaned_extra and "http" in cleaned_extra.lower()) or any(
            v in readme_text.lower() for v in ("youtube.com", "youtu.be", "drive.google.com", ".mp4")
        )
        if has_video_link and not cleaned_extra:
            cleaned_extra = "Video/media link found in README"

        return (
            RepoCheckResult(
                index=index,
                email=sub["email"],
                repo_url=page_url,
                owner=owner,
                repo=repo,
                reachable=True,
                http_status=200,
                has_readme=has_readme,
                readme_length=readme_len,
                has_tests=has_tests,
                has_docs=has_docs,
                extra_materials=cleaned_extra,
                card=card,  # type: ignore[arg-type]
                card_reason=reason,
            ),
            readme_text,
        )

    @staticmethod
    def compute_class_profile(results: list[RepoCheckResult]) -> dict[str, Any]:
        reachable = [r for r in results if r.reachable]
        lengths = [r.readme_length for r in reachable if r.has_readme]
        return {
            "total": len(results),
            "reachable": len(reachable),
            "green_cards": sum(1 for r in results if r.card == "green"),
            "yellow_cards": sum(1 for r in results if r.card == "yellow"),
            "red_cards": sum(1 for r in results if r.card == "red"),
            "median_readme_chars": int(statistics.median(lengths)) if lengths else 0,
            "pct_with_tests": round(100.0 * sum(1 for r in reachable if r.has_tests) / max(1, len(reachable)), 1),
            "pct_with_docs": round(100.0 * sum(1 for r in reachable if r.has_docs) / max(1, len(reachable)), 1),
            "pct_with_demo_media": round(
                100.0 * sum(1 for r in reachable if r.extra_materials) / max(1, len(reachable)), 1
            ),
        }

    async def _review_single_repo(
        self,
        result: RepoCheckResult,
        readme_text: str,
        profile: dict[str, Any],
        rubric: str,
    ) -> RepoCheckResult:
        if not result.reachable:
            return result

        median_len = profile["median_readme_chars"]
        pct_tests = profile["pct_with_tests"]
        local_cmp = (
            f"README length is {result.readme_length} chars vs class median {median_len} chars. "
            f"Tests signal: {'yes' if result.has_tests else 'no'} ({pct_tests}% of reachable class repos include tests); "
            f"Docs folder signal: {'yes' if result.has_docs else 'no'} ({profile['pct_with_docs']}% of class)."
        )

        if not self.llm.is_available or not readme_text:
            result.review_summary = result.card_reason
            result.strengths = [
                "Repository is public and accessible." if result.reachable else "",
                "Includes test directory/references." if result.has_tests else "Includes documentation signal." if result.has_docs else "Baseline submission accessible.",
            ]
            result.strengths = [s for s in result.strengths if s]
            result.gaps = [] if result.has_readme and result.has_tests else [
                g for g in (
                    "Missing or minimal README." if result.readme_length < 120 else "",
                    "No explicit tests folder detected." if not result.has_tests else "",
                ) if g
            ]
            result.class_comparison = local_cmp
            return result

        prompt = (
            f"Rubric / Assignment expectations:\n{rubric or 'Standard engineering repo: clear README, setup instructions, architecture/design, tests, and demo results.'}\n\n"
            f"Anonymized Class Profile ({profile['total']} submissions): {json.dumps(profile)}\n\n"
            f"Repo Signals: owner/repo={result.owner}/{result.repo}, card={result.card}, "
            f"readme_chars={result.readme_length}, has_tests={result.has_tests}, has_docs={result.has_docs}, "
            f"extra_materials={bool(result.extra_materials)}\n\n"
            f"<student_readme>\n{readme_text[:6000]}\n</student_readme>"
        )
        try:
            raw = await self.llm.generate_text(self.REVIEW_SYSTEM_PROMPT, prompt, json_mode=True)
            parsed = json.loads(strip_json_fences(raw))
            result.review_summary = str(parsed.get("review_summary", result.card_reason))
            result.strengths = [str(x) for x in (parsed.get("strengths") or [])][:4]
            result.gaps = [str(x) for x in (parsed.get("gaps") or [])][:4]
            result.class_comparison = str(parsed.get("class_comparison", local_cmp))
        except Exception as exc:
            result.review_summary = f"{result.card_reason} (LLM fallback: {exc})"
            result.class_comparison = local_cmp
        return result

    async def run_job_sync(
        self, submissions: list[dict[str, str]], rubric: str = "", max_repos: int = 15, job_id: str | None = None
    ) -> BatchHomeworkJob:
        """Execute batch inspection + comparative review and persist live progress."""
        selected = submissions[: max(1, min(max_repos, len(submissions)))]
        job = BatchHomeworkJob(
            id=job_id or str(uuid.uuid4()),
            created_at=utc_now_iso(),
            status="running",
            total=len(selected),
            completed=0,
            rubric=rubric.strip(),
        )
        self.store.save_homework_job(job)
        self.bus.publish("homework_progress", {"job_id": job.id, "completed": 0, "total": job.total})

        try:
            inspect_sem = asyncio.Semaphore(5)
            inspected: list[tuple[RepoCheckResult, str]] = []
            async with httpx.AsyncClient(follow_redirects=True, timeout=12.0) as client:

                async def _inspect_one(idx: int, sub: dict[str, str]) -> tuple[RepoCheckResult, str]:
                    async with inspect_sem:
                        return await self._inspect_repo(client, idx, sub)

                inspected = await asyncio.gather(*[_inspect_one(i + 1, s) for i, s in enumerate(selected)])

            results = [pair[0] for pair in inspected]
            readmes = {pair[0].index: pair[1] for pair in inspected}
            job.class_profile = self.compute_class_profile(results)

            llm_sem = asyncio.Semaphore(2)

            async def _review_one(res: RepoCheckResult) -> None:
                async with llm_sem:
                    await self._review_single_repo(res, readmes.get(res.index, ""), job.class_profile, job.rubric)
                    job.completed += 1
                    job.results = results
                    self.store.save_homework_job(job)
                    self.bus.publish("homework_progress", {"job_id": job.id, "completed": job.completed, "total": job.total})

            await asyncio.gather(*[_review_one(r) for r in results])
            job.status = "done"
            job.results = sorted(results, key=lambda r: r.index)
            self.store.save_homework_job(job)
            self.bus.publish("homework_done", {"job_id": job.id})
            return job
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            self.store.save_homework_job(job)
            self.bus.publish("homework_failed", {"job_id": job.id, "error": job.error})
            return job

    def start_batch_job(self, submissions: list[dict[str, str]], rubric: str = "", max_repos: int = 15) -> BatchHomeworkJob:
        """Spawn non-blocking background batch job and return its initial status immediately."""
        if not submissions:
            raise ServiceError("No repository submissions were found in the input.", 400)
        job_id = str(uuid.uuid4())
        job = BatchHomeworkJob(
            id=job_id,
            created_at=utc_now_iso(),
            status="running",
            total=min(max_repos, len(submissions)),
            completed=0,
            rubric=rubric.strip(),
        )
        self.store.save_homework_job(job)
        task = asyncio.create_task(self.run_job_sync(submissions, rubric=rubric, max_repos=max_repos, job_id=job_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    @staticmethod
    def export_job_csv(job: BatchHomeworkJob, base_url: str = "") -> bytes:
        """Export exact table Boaz requested: student, repo link, card, report link, comparative summary."""
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(
            [
                "Index",
                "Email",
                "Repo URL",
                "Card",
                "Card Reason",
                "README Chars",
                "Has Tests",
                "Has Docs",
                "Report Link",
                "Review Summary",
                "Class Comparison",
            ]
        )
        prefix = base_url.rstrip("/")
        for r in job.results:
            report_link = f"{prefix}/api/homework/report/{job.id}/{r.index}"
            writer.writerow(
                [
                    r.index,
                    r.email,
                    r.repo_url,
                    r.card.upper(),
                    r.card_reason,
                    r.readme_length,
                    "yes" if r.has_tests else "no",
                    "yes" if r.has_docs else "no",
                    report_link,
                    r.review_summary,
                    r.class_comparison,
                ]
            )
        return ("\ufeff" + buf.getvalue()).encode("utf-8")
