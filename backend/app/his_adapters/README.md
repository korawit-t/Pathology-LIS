# HIS (Hospital Information System) Integration

Connect to external HIS databases to pull patient data into the Pathology LIS system.

## Architecture

Uses the **Adapter Pattern** + **gitignored SQL files** to support multiple hospitals
and HIS types without modifying any tracked Python code.

```
Frontend (HIS Button)
    ↓
API: GET /his/patients?case_type=surgical
    ↓
Adapter Factory (selected by HIS_TYPE in .env)
    ↓
┌──────────────┬──────────────────────────────────────────┐
│ HOSxP        │ Custom SQL                               │
│ (hosxp.py)   │ (custom.py → reads data/his_{type}.sql) │
└──────┬───────┴──────────────────────┬───────────────────┘
       ↓                              ↓
    MySQL DB                   Any SQL database
```

---

## Configuration (.env)

```env
# Select HIS type: hosxp, custom
HIS_TYPE=hosxp

# Optional: name shown to staff on the HIS button / search screen
# (default: "HOSxP" for hosxp, "HIS" for custom)
HIS_DISPLAY_NAME=

# The hospital (its ID on Master Data > Hospitals) this HIS belongs to. Required when
# the LIS serves more than one hospital: an HN is only valid inside its own.
HIS_HOSPITAL_ID=

# Connection URL to the HIS database (any SQLAlchemy URL whose driver is installed)
HIS_DATABASE_URL=mysql+pymysql://user:password@host:3306/dbname?charset=utf8
```

For a non-HOSxP HIS, set `HIS_DISPLAY_NAME` to the program's real name
(e.g. `SSB`) so staff can see where imported data comes from.

> **Note:** If the password contains special characters (e.g. `@`), use URL encoding:
> `@` → `%40`, `#` → `%23`, `:` → `%3A`

---

## Features

Patient search is the one thing every adapter does. The rest are optional:
an adapter lists what it implements in `supported_features`, and callers check
`adapter.supports(HisFeature.X)` before using it, so a HOSxP-only query is
never run against another vendor's database.

| Feature | Used by | `hosxp` | `custom` | `file` |
|---|---|---|---|---|
| `patient_search` | HIS button on every case-registration form | ✓ | ✓ once a `data/*.sql` file exists | ✓ once `HIS_FILE_DIR` and `data/his_file_parser.py` exist |
| `appointments` | Outlab "Key" tab row expansion, malignancy alert | ✓ | — | — |
| `visits_today` | Outlab "Today's Patients" tab, scheduled outlab reminder | ✓ | — | — |
| `admission` | malignancy alert ("currently admitted") | ✓ | — | — |

`GET /his/info` reports all of this, and the frontend hides whatever isn't
available instead of showing a control that would fail:

```json
{
  "configured": true,
  "his_type": "custom",
  "display_name": "SSB",
  "features": {"patient_search": true, "appointments": false, "visits_today": false, "admission": false}
}
```

Calling an unsupported feature's endpoint returns **501**; no HIS at all
returns **503**.

---

## Supported Adapters

### 1. HOSxP (`HIS_TYPE=hosxp`)
- File: `app/his_adapters/hosxp.py`
- Database: MySQL (HOSxP)
- Configure form names via env vars (no code change needed):
  ```env
  HOSXP_FORM_SURGICAL=Surgical Pathology|Pathology
  HOSXP_FORM_GYNE=Gyne Cytology|Pap Smear
  HOSXP_FORM_NONGYNE=Non-Gyne Cytology|Cytology
  ```

### 2. Custom SQL (`HIS_TYPE=custom`)
- File: `app/his_adapters/custom.py`
- Reads SQL from `backend/data/` (gitignored — safe from `git pull`)
- Supports **per-case-type SQL files**:

| Case Type | SQL File | Fallback |
|---|---|---|
| surgical | `data/his_surgical.sql` | `data/his_custom_query.sql` |
| gyne | `data/his_gyne.sql` | `data/his_custom_query.sql` |
| nongyne | `data/his_nongyne.sql` | `data/his_custom_query.sql` |

Use the fallback (`his_custom_query.sql`) if your HIS query is identical for all case types.

### 3. Files dropped in a folder (`HIS_TYPE=file`)
For a HIS the LIS cannot query: the HIS writes **one text file per order**
into a folder the LIS can read, and the LIS reads them itself.

- Files: `app/his_adapters/file_inbox.py` (search), `app/his_inbox/` (settings,
  folder scanner, background loop), `app/crud/his_inbox.py`
- No `HIS_DATABASE_URL`: orders are read into two tables of the LIS database
  (`his_inbox_files` — which file versions were read, no patient data;
  `his_inbox_orders` — the orders), and the HIS button searches those
- The hospital's file layout lives in **`backend/data/his_file_parser.py`**
  (gitignored), copied from `his_file_parser.py.example`

```
HIS ── writes LN<Labno>.TXT ──► shared folder ──(read-only)──► LIS backend
                                                  every HIS_FILE_POLL_SECONDS:
                                                  new or rewritten files
                                                  → data/his_file_parser.py
                                                  → his_inbox_orders
                                                  ◄── HIS button on case registration
```

```env
HIS_TYPE=file
HIS_DISPLAY_NAME=          # the HIS program's name as staff know it
HIS_FILE_DIR=/his_inbox    # the folder as the backend sees it (/his_inbox under Docker)
HIS_FILE_POLL_SECONDS=60
HIS_FILE_RETENTION_DAYS=90
# Which of the HIS's lab names are which case type (pipe-separated, like
# HOSXP_FORM_*). A case type left empty shows every order.
HIS_FILE_FORM_SURGICAL=Organ no LN (1200)
HIS_FILE_FORM_GYNE=
HIS_FILE_FORM_NONGYNE=
```

What the LIS does, so the parser doesn't have to:

- **Encoding** — UTF-8 (with or without BOM), else Thai Windows (CP874)
- **Half-written files** — a file is read only once its size and mtime are
  the same at two checks in a row (no dependence on the HIS server's clock),
  so a new order shows up within about two `HIS_FILE_POLL_SECONDS`
- **Corrections** — a file the HIS rewrites is read again and replaces its
  orders; the order date stays the time the first version was written
- **Files the HIS deletes** keep their orders: clearing the folder is not
  cancelling an order. The LIS never moves or deletes the HIS's files, so the
  HIS side must clear old files, or every check lists an ever-growing folder
- **Retention** — once a day, orders (and the record of their files) older
  than `HIS_FILE_RETENTION_DAYS` are deleted; files that old are never read.
  The inbox holds the name, CID and birth date of every patient the HIS sends,
  including those who never become a case
- **Bad lines** — skipped and recorded in `his_inbox_files.error_message`
  (not in the container log, since messages can quote patient data). When the
  parser changes, files it rejected are read again
- **No order date, doctor, AN/VN or scheme in the file?** The file's write
  time stands in for the order date; the rest are left empty for staff to fill

**Parser contract** (`backend/data/his_file_parser.py`):

| Name | What it is |
|---|---|
| `FILENAME_PATTERN` | compiled regex (or pattern string, matched ignoring case) for the order files' names; anything else in the folder is ignored |
| `parse_line(filename, line) -> dict` | one non-blank line as a dict of `HisPatientResult` fields (`hn`, `pname`, `fname`, `lname`, `birthday` yyyy-mm-dd, `cid`, `gender`, `gender_code` 1/2, `lab_order_number`, `department`, `ward`, `form_name`, …); raise `ValueError` for a line that can't be used. Age is computed from `birthday` at search time |

Under Docker the parser is copied into the image at build time: after
changing it, run `docker compose -f docker-compose.yml up -d --build`.

**Docker on Linux, folder on a share on the HIS side:**

1. Mount the share read-only on the LIS server, readable by the container's
   user (uid 1001), e.g. in `/etc/fstab`:
   ```
   //his-server/lis_drop  /mnt/his_drop  cifs  ro,credentials=/etc/lis-his-drop.cred,uid=1001,gid=1001,_netdev,nofail  0  0
   ```
   (`/etc/lis-his-drop.cred` holds `username=` / `password=`, `chmod 600`.)
2. Root `.env`: `HIS_FILE_HOST_PATH=/mnt/his_drop` — compose mounts it at
   `/his_inbox` in the backend, read-only.
3. `backend/.env`: `HIS_TYPE=file`, `HIS_FILE_DIR=/his_inbox` and the rest above.
4. The share must be mounted **before** the containers start: a mount that
   appears later is not seen by a running container (`docker compose restart
   backend`). An unmounted share looks like an empty folder; the HIS search
   screen shows when the newest file arrived, and a warning when the folder
   can't be read (`GET /his/inbox-status`).

---

## Deploying at Multiple Hospitals

Each hospital only needs:

1. **`.env`** (gitignored) — set `HIS_TYPE`, `HIS_DATABASE_URL`, and any credentials
2. **`backend/data/*.sql`** (gitignored via `backend/data/*.sql`) — hospital-specific SQL

```
Hospital A (HOSxP)           Hospital B (custom HIS)
.env:                        .env:
  HIS_TYPE=hosxp               HIS_TYPE=custom
  HIS_DATABASE_URL=...         HIS_DATABASE_URL=...
  HOSXP_FORM_SURGICAL=...
                               data/his_surgical.sql   ← never committed
                               data/his_gyne.sql
                               data/his_nongyne.sql
```

`git pull` can run freely on both — no tracked file is hospital-specific.

---

## Adding Custom SQL for a New Hospital

1. Copy the example templates:
   ```bash
   cd backend
   cp data/his_surgical.sql.example  data/his_surgical.sql
   cp data/his_gyne.sql.example      data/his_gyne.sql
   cp data/his_nongyne.sql.example   data/his_nongyne.sql
   ```

2. Edit each `.sql` file to match your HIS database schema.
   The examples use a HOSxP-like schema — adjust table and column names.

3. Set in `.env`:
   ```env
   HIS_TYPE=custom
   HIS_DATABASE_URL=mysql+pymysql://user:pass@host:3306/dbname?charset=utf8
   ```

4. **Required SQL bind parameters:**
   - `:hn` — Hospital Number filter (empty string = no filter)
   - `:date_start` — `"YYYY-MM-DD 00:00:00"`
   - `:date_end` — `"YYYY-MM-DD 23:59:59"`

5. **Required return columns:**
   `an`, `vn`, `hn`, `gender`, `gender_code`, `nationality`, `pname`, `fname`,
   `lname`, `birthday`, `cid`, `lab_order_number`, `doctor`, `order_date`,
   `department`, `form_name`, `ward`, `pttype`, `age`

---

## Adding a New Python Adapter (Advanced)

Only needed if the adapter logic cannot be expressed in SQL alone
(e.g. calls an HTTP API, or requires complex Python transformations).

1. Create `app/his_adapters/your_his.py` extending `HisAdapterBase`
2. Implement `his_name` and `search_patients`; for each optional feature you
   support, override its method (`get_appointments`, `get_future_appointments`,
   `get_hns_with_visit_today`, `get_active_admission`) **and** add it to
   `supported_features`
3. Register it in `app/his_adapters/__init__.py`
4. Set `HIS_TYPE=your_his` in `.env`

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/his/patients` | Search patients from HIS database |
| GET | `/his/appointments` | A patient's appointments (`appointments` feature) |
| GET | `/his/visits-today` | HNs that visited today (`visits_today` feature) |
| GET | `/his/info` | Connected HIS, its display name, and its features |
| GET | `/his/inbox-status` | `HIS_TYPE=file` only: newest file, last folder check and its error |

**Parameters for `/his/patients`:**

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `hn` | string | No | Patient Hospital Number |
| `date_start` | string | Yes | Start date (yyyy-mm-dd) |
| `date_end` | string | Yes | End date (yyyy-mm-dd) |
| `case_type` | string | No | `surgical` / `gyne` / `nongyne` (default: surgical) |

---

## File Structure

```
app/
├── his_adapters/
│   ├── __init__.py       # Base class, HisFeature, Factory
│   ├── hosxp.py          # HOSxP adapter (config via env vars)
│   ├── custom.py         # Custom SQL adapter (reads from data/*.sql)
│   ├── file_inbox.py     # File-drop adapter (searches orders read by his_inbox/)
│   ├── ssb.py            # Deprecated — use HIS_TYPE=custom instead
│   └── README.md         # This file
├── his_inbox/            # HIS_TYPE=file: settings, parser loader, folder scanner, loop
├── db/
│   └── his_database.py   # HIS MySQL connection engine
├── routers/
│   └── his.py            # API endpoints
└── schemas/
    └── his.py            # Pydantic response schemas

backend/
└── data/                 # *.sql and his_file_parser.py are gitignored
    ├── .gitkeep
    ├── his_surgical.sql.example   # Template — copy and rename
    ├── his_gyne.sql.example
    ├── his_nongyne.sql.example
    ├── his_file_parser.py.example # HIS_TYPE=file template
    ├── his_surgical.sql           # Hospital-specific (gitignored)
    ├── his_gyne.sql               # Hospital-specific (gitignored)
    ├── his_nongyne.sql            # Hospital-specific (gitignored)
    └── his_file_parser.py         # Hospital-specific (gitignored)
```
