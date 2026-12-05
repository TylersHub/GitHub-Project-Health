-- GitHub Project Health, Team 4345
-- 001_init: schema, tables, dashboard view, roles
-- Everything lives in schema ghph, which is NOT exposed through the Supabase REST API.
-- Schema changes go through new migration files, never ad hoc from the loader.

create schema if not exists ghph;

-- 1. Raw entities ---------------------------------------------------------

create table ghph.repos (
    repo_id              bigint primary key,          -- GitHub numeric repo id
    full_name            text not null unique,        -- owner/name
    owner_login          text not null,
    description          text,
    primary_language     text,
    topics               text[] not null default '{}',
    stars                integer,                     -- value at snapshot_at, NOT at t0
    forks                integer,                     -- value at snapshot_at, NOT at t0
    open_issues          integer,
    is_fork              boolean not null default false,
    license_spdx         text,
    default_branch       text,
    created_at           timestamptz not null,
    pushed_at            timestamptz,
    archived             boolean not null default false,
    archived_detected_at timestamptz,                 -- API gives no archive date; first time we saw it archived
    snapshot_at          timestamptz not null default now()
);
comment on column ghph.repos.stars is 'value at snapshot_at, NOT at t0';
comment on column ghph.repos.forks is 'value at snapshot_at, NOT at t0';
comment on column ghph.repos.archived_detected_at is 'API gives no archive date; first time we saw it archived';

-- One row per identity. author_key is 'gh:<user id>' for linked accounts
-- or 'email:<sha256 of lowercased email>' for commits with no linked account.
create table ghph.authors (
    author_id      bigint generated always as identity primary key,
    author_key     text not null unique,
    github_user_id bigint unique,
    login          text,
    is_bot         boolean not null default false     -- dependabot, github-actions, renovate, *[bot]
);
comment on column ghph.authors.author_key is 'gh:<user id> for linked accounts, email:<sha256 of lowercased email> otherwise';

create table ghph.commits (
    repo_id      bigint not null references ghph.repos(repo_id) on delete cascade,
    sha          char(40) not null,
    author_id    bigint references ghph.authors(author_id),
    authored_at  timestamptz not null,
    committed_at timestamptz not null,
    is_merge     boolean not null default false,
    primary key (repo_id, sha)                        -- same sha can appear in forks
);
create index commits_repo_time_idx on ghph.commits (repo_id, authored_at);
create index commits_author_idx    on ghph.commits (author_id);

-- Releases and bare tags both count for the stagnation label.
create table ghph.releases (
    repo_id       bigint not null references ghph.repos(repo_id) on delete cascade,
    tag_name      text not null,
    source        text not null check (source in ('release', 'tag')),
    published_at  timestamptz,                         -- for bare tags: date of the tagged commit
    is_prerelease boolean not null default false,
    primary key (repo_id, tag_name)
);
create index releases_repo_time_idx on ghph.releases (repo_id, published_at);

-- Issues and pull requests (the issues endpoint returns both).
create table ghph.issues (
    repo_id           bigint not null references ghph.repos(repo_id) on delete cascade,
    number            integer not null,
    is_pr             boolean not null,
    author_id         bigint references ghph.authors(author_id),
    state             text not null check (state in ('open', 'closed')),
    created_at        timestamptz not null,
    closed_at         timestamptz,
    merged_at         timestamptz,                     -- PRs only
    first_response_at timestamptz,                     -- first comment by someone other than the author, bots excluded
    comment_count     integer not null default 0,
    primary key (repo_id, number)
);
create index issues_repo_time_idx on ghph.issues (repo_id, created_at);
create index issues_author_idx    on ghph.issues (author_id);

-- Lets the loader resume after a rate limit stop instead of starting over.
create table ghph.ingest_log (
    repo_id    bigint not null,
    endpoint   text not null,                          -- commits, releases, tags, issues, repo
    status     text not null check (status in ('ok', 'partial', 'error')),
    pages      integer,
    rows       integer,
    message    text,
    fetched_at timestamptz not null default now(),
    primary key (repo_id, endpoint)
);

-- 2. Modeling tables --------------------------------------------------------

-- Features use only data from BEFORE t0. Window length is stored, not assumed,
-- because the team has not settled 90 days versus 12 months.
create table ghph.repo_features (
    repo_id                    bigint not null references ghph.repos(repo_id) on delete cascade,
    t0                         date not null,
    feature_window_days        integer not null,
    -- Model A (basic)
    log_stars                  real,
    log_forks                  real,
    repo_age_days              integer,
    open_issues_at_t0          integer,
    days_since_last_commit     integer,
    -- Model B adds
    contributors_window        integer,                -- unique human authors in window
    top_contributor_share      real check (top_contributor_share between 0 and 1),
    bus_factor_50              integer,                -- fewest authors covering 50 percent of human commits
    median_first_response_hrs  real,
    median_close_hrs           real,
    issue_close_rate           real check (issue_close_rate between 0 and 1),
    pr_merge_rate              real check (pr_merge_rate between 0 and 1),
    releases_prior_12m         integer,
    computed_at                timestamptz not null default now(),
    primary key (repo_id, t0)
);
comment on column ghph.repo_features.bus_factor_50 is 'fewest human authors covering 50 percent of human commits in the window';

-- Labels use only data from AFTER t0. The definition is written into the table
-- so nobody can quietly compute it differently in a notebook.
create table ghph.repo_labels (
    repo_id             bigint not null references ghph.repos(repo_id) on delete cascade,
    t0                  date not null,
    label_window_months smallint not null default 12,
    human_commits       integer not null,
    had_release         boolean not null,
    archived_in_window  boolean not null default false,
    stagnant            boolean generated always as
                          ((human_commits < 5 and not had_release) or archived_in_window) stored,
    computed_at         timestamptz not null default now(),
    primary key (repo_id, t0)
);

create table ghph.predictions (
    repo_id         bigint not null references ghph.repos(repo_id) on delete cascade,
    t0              date not null,
    model           text not null check (model in ('A', 'B')),
    run_id          text not null,                      -- e.g. git sha or date of the training run
    split           text not null check (split in ('train', 'test')),
    probability     real not null check (probability between 0 and 1),
    predicted_label boolean,
    created_at      timestamptz not null default now(),
    primary key (repo_id, t0, model, run_id)
);

-- 3. Dashboard view (the only object Tableau needs) -------------------------

create view ghph.v_dashboard with (security_invoker = true) as
with latest as (
    select distinct on (repo_id, t0, model)
           repo_id, t0, model, split, probability
    from ghph.predictions
    order by repo_id, t0, model, created_at desc
)
select r.repo_id,
       r.full_name,
       r.primary_language,
       r.stars,
       r.forks,
       r.archived,
       f.t0,
       f.contributors_window,
       f.top_contributor_share,
       f.bus_factor_50,
       f.days_since_last_commit,
       f.releases_prior_12m,
       l.stagnant,
       a.probability            as prob_model_a,
       b.probability            as prob_model_b,
       coalesce(b.split, a.split) as split
from ghph.repos r
join ghph.repo_features f on f.repo_id = r.repo_id
left join ghph.repo_labels l on l.repo_id = f.repo_id and l.t0 = f.t0
left join latest a on a.repo_id = f.repo_id and a.t0 = f.t0 and a.model = 'A'
left join latest b on b.repo_id = f.repo_id and b.t0 = f.t0 and b.model = 'B';

-- 4. Access -----------------------------------------------------------------

revoke all on schema ghph from public, anon, authenticated;

create role ghph_writer nologin;   -- loader, feature and model scripts
create role ghph_reader nologin;   -- Tableau, analysis notebooks

grant usage on schema ghph to ghph_writer, ghph_reader;

grant select, insert, update, delete on all tables in schema ghph to ghph_writer;
grant select                         on all tables in schema ghph to ghph_reader;

alter default privileges in schema ghph grant select, insert, update, delete on tables to ghph_writer;
alter default privileges in schema ghph grant select on tables to ghph_reader;

-- Login users. They have NO password until one is set in the SQL editor,
-- so they cannot connect yet. Passwords never go into a migration file.
create role ghph_loader  login in role ghph_writer;
create role ghph_tableau login in role ghph_reader;

alter role ghph_tableau set statement_timeout = '60s';
alter role ghph_tableau set default_transaction_read_only = on;
