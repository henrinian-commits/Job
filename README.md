# Job Radar

Personal job-posting dashboard deployed at https://signals-dorong2.vercel.app

- `index.html`: dashboard UI
- `jobs.json`: collected and scored job postings

Deployment: Vercel Git integration on `main`.

## Autonomous daily refresh

GitHub Actions workflow `.github/workflows/job-radar.yml` runs at 09:00 Asia/Seoul
(the hosting service may delay the start). It independently queries public official
Workday, Greenhouse, Teradyne and Texas Instruments recruiting feeds, checks
known deadlines, updates `jobs.json` only for verified material changes, and
pushes to `main` using the ephemeral Actions `GITHUB_TOKEN`. High-scoring new
vacancies also generate a single GitHub issue notification. No local PC,
ChatGPT conversation, COS process, PAT, AI API key or manual permission prompt
is needed for the daily run.

The 21 individual Korean-company IP search queries run every day, but search
engine results are **leads only**; unverified results are not published.
Automatic discovery is limited to supported official recruiting sources, so
some employer-specific platforms still require later connector development.

To test locally without changing data: `python scripts/job_radar.py --skip-ip`.
To verify the job feed schema: `python scripts/post_run.py --validate`.
To run immediately in the cloud: GitHub repository → Actions → Job Radar Daily →
Run workflow.
