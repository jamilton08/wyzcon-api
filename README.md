# Wyzcon Worlds API

The server behind teacher accounts and assignments for [Wyzcon Worlds](https://github.com/jamilton08/wyzcon-worlds).
It is step 2a of that project's roadmap. The design it follows is `docs/STEP-2-TEACHERS.md` in
the site's repo.

## What it does

A teacher signs up, stores a public key, and makes an assignment. That gives a short code.
A student opens the code's link on the site, plays, and the lesson kit sends back the result
**sealed** to the teacher's public key. The teacher's browser downloads the sealed results
and opens them with the private key.

The server stores sealed results and cannot open them. It never receives a private key, a
student's name, a score or a log. For each result it writes down exactly this:

| Field | What it is |
| --- | --- |
| `envelope` | the sealed file, as it arrived |
| `kid` | the id of the key it was sealed to |
| `run` | the run id the server handed out when the student opened the link |
| `opened_at` | when the server handed out that run id |
| `received_at` | when the sealed file arrived |

A result whose readable part carries anything else (a `student` field, for one) is refused,
not stored.

**Team assignments are different, on purpose.** When a teacher turns on teams for an
assignment, the server can read what a team shares while it plays: members' names, the
team's shared state, a running score and the log. That is how teammates stay in step and how
the teacher's live board works. The team's final result is still sealed. A team's readable
data is deleted with its assignment, and 7 days after the assignment closes
(`TEAM_RETENTION_DAYS`, by `manage.py purge_closed`). An assignment without teams keeps
nothing readable.

Sealing keeps a result private. It does not prove a result is real: anyone with the public
key can seal a made-up score. The run id and the two times are there so a teacher's grader
can flag results that do not add up.

## Routes

Students, no sign-in:

```
GET  /api/a/<code>/               world, title, class label, due date, public key, kid, a fresh run id
POST /api/a/<code>/submissions/   body: the sealed file. Answers with a receipt.
```

The signed-in teacher (`Authorization: Bearer <token>`), own rows only:

```
POST /api/auth/signup/   POST /api/auth/login/   POST /api/auth/logout/
GET  /api/auth/me/       DELETE /api/auth/me/    (deletes the account and everything under it)
POST /api/auth/password/forgot/   emails a reset link (no sign-in; never says whether the account exists)
POST /api/auth/password/reset/    sets a new password from that link and ends every sign-in
GET  /api/key/           PUT /api/key/
GET  /api/assignments/   POST /api/assignments/
GET  /api/assignments/<id>/   PATCH   DELETE
GET  /api/assignments/<id>/submissions/
```

Teams (only for an assignment made with `group_mode`):

```
POST /api/teams/                  make a team     {assignment: <code>, name, team?}
POST /api/teams/join/             join one        {code, name}
GET  /api/teams/<code>/?token=    the team and its shared state
POST /api/teams/<code>/submit/    the team's sealed result        POST /api/teams/<code>/leave/
WS   /ws/team/<code>/?token=      the live room: shared state, log entries, positions, presence

GET  /api/assignments/<id>/board/     the teacher's live board (own assignments only)
GET  /api/teams/<code>/log/   POST /api/teams/<code>/close/   DELETE /api/teams/<code>/
```

`GET /api/health/` answers `{"ok": true}`.

Another teacher's assignment answers "not found" on every route, the same as one that does
not exist.

## Run it on your computer

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver 8000
```

With nothing set it runs in development mode: a SQLite file, a throwaway secret key, and the
site at `http://localhost:5173` allowed to call it.

## Tests

```bash
.venv/bin/python manage.py test          # 57 tests: every route, one teacher against another, the team room
node scripts/e2e.mjs http://127.0.0.1:8000
ORIGIN=http://localhost:5173 node scripts/e2e-teams.mjs http://127.0.0.1:8000
```

`scripts/e2e.mjs` plays a whole assignment against a running server with real keys: two
teachers and a student. It seals a result the way the lesson kit does, opens it as the
teacher, restores the key from its locked backup, and checks the second teacher sees
nothing. It deletes its two test accounts when it ends.

## Where things live

```
config/         settings, addresses, the gate that turns away other sites
accounts/       teachers, sign-ins, grading keys   (keys.py checks a public key and works out its id)
assignments/    assignments, sealed results        (runs.py: run ids, envelope.py: what a result may carry)
teams/          team codes, members, the live room (consumers.py is the websocket)
scripts/        entrypoint.sh (container start), backup.sh, e2e.mjs
compose.yml     the app, Postgres, Redis (a relay for team rooms) and Caddy (HTTPS) on one small server
docs/DEPLOY.md  putting it on the server, updating it, backing it up
```

## Choices made here that the design left open

Change any of these in `.env` or the code; none is locked in.

- **Sign-in is a token in a header, not a cookie.** It works from any site address that is on
  the allowed list, and another site cannot make a signed-in request. A sign-in lasts 14 days.
- **Sign-up needs an invite code** when `SIGNUP_INVITE_CODE` is set. Empty means open sign-up.
- **Password reset is by email**, once `EMAIL_HOST` and the lines under it are set in `.env`
  (`docs/DEPLOY.md`). Until then the API answers that reset is not set up. Resetting a
  password never touches the grading key. There is still no email check at sign-up.
- **Closed assignments are kept 180 days**, then `manage.py purge_closed` deletes them and
  their results. Nothing runs it on a schedule until you add the cron line in `docs/DEPLOY.md`.
- **Limits:** a sealed result up to 512 kB, 500 results per assignment, and per-address rate
  limits that are loose on the two student routes because a whole school can share one address.
- **Written new, not copied from the TechHub backend.** The design said to copy and strip it.
  Its models store names, scores and team state in the clear, so 2a would have used none of
  them as they were. This is smaller, and every route has tests.

## Not built yet

- The site's side: the `/a/<code>` page, `/teach`, the grader, and lesson kit 2.1.
- The site's side of teams: the kit pointed at these routes, and the live board page.
- An email check at sign-up, and copying backups off the server.
