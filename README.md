# Internship watcher

Checks for new software, data, AI, ML and hardware internships about every 5 minutes on GitHub Actions and sends each new one to your phone. Tapping an alert opens the application page.

**Sources:** the SimplifyJobs and vanshb03 internship lists, plus the public Greenhouse, Lever and Ashby job boards of every company those lists mention with a matching role. New companies are added automatically.

**Not polled:** LinkedIn, Handshake and Jobright. Turn on job alerts in their own apps. Companies that use other systems, such as Workday, are only covered through the two lists.

## Setup

1. **Phone:** install the ntfy app, tap +, and subscribe to the topic in your local `.env` file (the part after `NTFY_TOPIC=`). Anyone who knows the topic can read your alerts, so keep it private.
2. **GitHub:** create a new empty **public** repository. Public repositories get free Actions minutes. This often a schedule would use up a private repository's allowance.
3. **Push** this folder to it. `.env` is ignored and must stay out of the repository.
4. **Secret:** in Settings > Secrets and variables > Actions, add a repository secret named `NTFY_TOPIC` with the same topic.
5. **Test:** in Actions > Watch for internships > Run workflow, tick the test box and run it. Your phone should buzz. The schedule then runs by itself.

If the logs show `notification failed (429)`, ntfy is limiting GitHub's shared addresses. Unsent alerts retry on the next check. To avoid it, create a free ntfy account and add its access token as a secret named `NTFY_TOKEN`.

## Settings (`config.json`)

| Setting | Effect |
|---|---|
| `us_only` | `true` skips jobs whose locations are all recognisably outside the US. Unclear locations still alert |
| `extra_locations` | Places to allow as well when `us_only` is on, such as `"Toronto"` |
| `role_keywords` | A job title must contain one of these |
| `exclude_keywords` | Titles containing any of these are skipped, including PhD roles |
| `feed_categories` | SimplifyJobs categories that are always included |
| `extra_boards` | More Greenhouse, Lever or Ashby job board links to watch |
| `max_alerts_per_check` | Above this, the rest arrive as a combined message |

After a settings change, the first check records everything already open without alerting.

## Eligibility check

When the secret `GRADUATION_YEAR` is set, each new posting's description is read before alerting. It is skipped only when it clearly requires an earlier graduation date, junior or senior standing, or a graduate degree. Each alert says what was found, and matches that suit early students arrive at the highest priority with a star. Remove the secret to turn the check off. Skipped postings are listed in the run logs.

## Good to know

- GitHub can delay or skip scheduled runs when it is busy, so some checks will be late.
- `state.json` is the list of postings already seen. Do not delete it unless you want a silent restart.
- Run tests with `python -m unittest tests/test_watcher.py`. Preview matches with `python watcher.py --dry-run`.
