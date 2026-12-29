# Tahoe road alert
Emails road, snow and camera status for I-80 and US-50 about every 15 minutes.

## Setup
1. Create a **public** GitHub repository.
2. Upload these files, keeping the path `.github/workflows/alert.yml`
   (if the upload skips the hidden folder, use Add file > Create new file and type that path).
3. Turn on Google 2-Step Verification, then create an App Password.
4. Repository Settings > Secrets and variables > Actions, add:
   `GMAIL_USER`, `GMAIL_APP_PASSWORD`, and optionally `EMAIL_TO`.
5. Actions tab > Tahoe alert > Run workflow. Check your inbox and spam.

YOLO needs no setup or account. The workflow installs it and downloads the model.

## Check it
- The PROBLEMS section of each email should say `none`.
- Compare vehicle counts with the attached images.
- No email for 30 minutes means something is wrong: check the Actions tab.

## More reliable timing (recommended)
GitHub's schedule can run late or skip. At cron-job.org, make a job every 15 minutes:
- POST `https://api.github.com/repos/OWNER/REPO/actions/workflows/alert.yml/dispatches`
- Headers: `Authorization: Bearer TOKEN`, `Accept: application/vnd.github+json`
- Body: `{"ref":"main"}`

TOKEN is a fine-grained GitHub token for this repo only, with Actions read and write.
Once it works, delete the `schedule` lines to avoid duplicate emails.

## Run on your laptop
`pip install -r requirements.txt`, then `python alert.py --dry-run` (prints, no email).

## Limits
Urgency thresholds are rough rules of thumb. Full road closures are not detected.
The camera count shows vehicles in view, not speed.
After your trip, disable the workflow.
