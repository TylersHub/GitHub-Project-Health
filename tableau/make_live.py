"""Replace workbook file/extract relations with live PostgreSQL custom SQL."""

import argparse
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
QUERIES = {
    "results.csv": "model_results.sql",
    "predictions.csv": "model_scores.sql",
    "labels.csv": "repositories.sql",
    "ab_disagreements.csv": "disagreements.sql",
    "ghph_cleaned.csv": "repositories.sql",
    "ghph_outcome_audit.csv": "repositories.sql",
    "Custom SQL Query": "monthly_commits.sql",
    "mv_repo_month": "monthly_rollups.sql",
}


def query_types(connection):
    columns = {}
    for name in set(QUERIES.values()):
        query = (ROOT / "db" / "tableau" / name).read_text(encoding="utf-8")
        with connection.cursor() as cursor:
            cursor.execute(f"select * from ({query}) source limit 0")
            columns[name] = {column.name: column.type_code for column in cursor.description}
    return columns


def convert(workbook, destination, connection=None):
    types = query_types(connection) if connection is not None else {}
    with zipfile.ZipFile(workbook) as archive:
        names = [name for name in archive.namelist() if name.endswith(".twb")]
        if len(names) != 1:
            raise ValueError("Expected exactly one Tableau workbook")
        root = ET.fromstring(archive.read(names[0]))
    template = root.find(".//named-connection/connection[@class='postgres']")
    if template is None:
        raise ValueError("Workbook needs an existing Supabase PostgreSQL connection")
    settings = {key: template.get(key, "") for key in ("server", "port", "dbname")}
    username = template.get("username", "")
    project_ref = username.split(".", 1)[1] if "." in username else None
    settings.update(class_="postgres", authentication="username-password", sslmode="require",
                    username=f"ghph_tableau.{project_ref}" if project_ref else "ghph_tableau")
    settings["class"] = settings.pop("class_")
    for datasource in root.findall("./datasources/datasource"):
        connection = datasource.find("connection")
        if connection is None:
            continue
        for parent in datasource.iter():
            for child in list(parent):
                if child.tag in ("extract", "extract-relation") or (
                    child.tag == "properties" and child.get("context") == "extract"
                ):
                    parent.remove(child)
        named = connection.find("named-connections")
        if named is None:
            raise ValueError("Unexpected connection structure")
        mapping = {}
        for item in named:
            old_name = item.get("name")
            new_name = "postgres." + old_name.split(".", 1)[-1]
            mapping[old_name] = new_name
            item.set("name", new_name)
            item.set("caption", "Supabase warehouse")
            for child in list(item):
                item.remove(child)
            ET.SubElement(item, "connection", settings)
        for relation in datasource.findall(".//relation"):
            old_connection = relation.get("connection")
            if old_connection in mapping:
                relation.set("connection", mapping[old_connection])
            name = relation.get("name")
            if name in QUERIES:
                for child in list(relation):
                    relation.remove(child)
                relation.attrib.pop("table", None)
                relation.set("type", "text")
                relation.text = (ROOT / "db" / "tableau" / QUERIES[name]).read_text(encoding="utf-8")
        records = connection.find("metadata-records")
        if records is not None:
            for record in list(records):
                if record.get("class") == "capability":
                    records.remove(record)
                    continue
                if record.get("class") == "column":
                    remote_type = record.find("remote-type")
                    if remote_type is not None:
                        parent = record.findtext("parent-name", "").strip("[]")
                        columns = types.get(QUERIES.get(parent), {})
                        name = record.findtext("remote-name")
                        if types and parent in QUERIES and name not in columns:
                            raise ValueError(f"Missing database field: {parent}.{name}")
                        if name in columns:
                            remote_type.text = str(columns[name])
        for element in datasource.iter():
            for key in ("password", "directory", "filename"):
                element.attrib.pop(key, None)
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    validate(root)
    temporary = destination.with_suffix(".twbx.tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(names[0], data)
    temporary.replace(destination)


def validate(root):
    if (root.findall(".//extract") or root.findall(".//extract-relation")
            or root.findall(".//properties[@context='extract']")):
        raise ValueError("Extracts remain in workbook")
    for connection in root.findall(".//connection"):
        if connection.get("class") not in ("federated", "postgres"):
            raise ValueError("Non-PostgreSQL connection remains")
        if connection.get("password"):
            raise ValueError("Saved password must not be packaged")
        if connection.get("class") == "postgres":
            if not connection.get("username", "").startswith("ghph_tableau"):
                raise ValueError("Workbook must use the read-only Tableau role")
    for relation in root.findall(".//relation"):
        table = relation.get("table", "").lower()
        if table.endswith("#csv]") or table.startswith("[extract]."):
            raise ValueError("File or extract relation remains")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, default=ROOT / "tableau" / "GitHub_Project_Health.twbx")
    parser.add_argument("--output", type=Path, help="Default: replace the workbook in place")
    parser.add_argument("--offline", action="store_true", help="Keep cached field types without querying Supabase")
    args = parser.parse_args()
    if args.offline:
        convert(args.workbook, args.output or args.workbook)
        return
    import psycopg
    sys.path.insert(0, str(ROOT / "test"))
    from supabase_loader import setting
    url = setting("GHPH_TABLEAU_DATABASE_URL")
    if not url:
        raise RuntimeError("Configure GHPH_TABLEAU_DATABASE_URL, or use --offline")
    try:
        with psycopg.connect(url, connect_timeout=20) as db:
            if not db.pgconn.ssl_in_use:
                raise RuntimeError("The Tableau metadata connection must use SSL")
            db.execute("begin transaction read only")
            convert(args.workbook, args.output or args.workbook, db)
    except psycopg.Error as error:
        raise RuntimeError(f"Tableau metadata failed: {type(error).__name__} SQLSTATE={error.sqlstate}") from None


if __name__ == "__main__":
    main()
