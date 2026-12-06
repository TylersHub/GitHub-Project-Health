-- An explicitly verified canonical human resolves an otherwise unknown identity.
begin;

create or replace view ghph.human_identities as
select a.author_id, coalesce(a.canonical_author_id, a.author_id) as person_id,
       canonical.author_id is not null as canonical_confirmed
from ghph.authors a
left join ghph.authors canonical on canonical.author_id = a.canonical_author_id
where not a.is_bot and (
    (canonical.author_id is null and a.is_human)
    or (canonical.is_human and not canonical.is_bot)
);

comment on view ghph.human_identities is
    'Only API-verified humans or identities explicitly linked to a verified canonical human; canonical links must point directly to the final person';

commit;
