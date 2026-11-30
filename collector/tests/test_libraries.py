"""The website's own libraries, read from lock files: only reading, only production libraries, only names and versions leave the machine."""

import json

from collector.actions import ContainerInfo
from collector.libraries import (
    COMPOSE_DIR_LABEL,
    MAX_PACKAGES,
    REPORT_EVERY_SEC,
    LibrariesReporter,
    compose_folders,
    find_lockfiles,
    parse_composer_lock,
    parse_package_lock,
    parse_pipfile_lock,
    parse_poetry_lock,
    parse_requirements,
    read_libraries,
)
from collector.sender import build_payload


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_npm_v3_lock_gives_production_libraries_with_exact_versions_and_skips_dev_and_the_root(tmp_path):
    lock = {"lockfileVersion": 3, "packages": {
        "": {"name": "app", "version": "1.0.0"},
        "node_modules/express": {"version": "4.17.1"},
        "node_modules/express/node_modules/qs": {"version": "6.7.0"},
        "node_modules/@scope/pkg": {"version": "2.0.0"},
        "node_modules/jest": {"version": "29.0.0", "dev": True},
        "../shared": {"link": True, "resolved": "x"},
    }}
    write(tmp_path / "package-lock.json", json.dumps(lock))
    assert parse_package_lock(str(tmp_path / "package-lock.json")) == [("npm", "express", "4.17.1"), ("npm", "qs", "6.7.0"), ("npm", "@scope/pkg", "2.0.0")]


def test_npm_v1_lock_is_read_too(tmp_path):
    lock = {"lockfileVersion": 1, "dependencies": {"a": {"version": "1.0.0", "dependencies": {"b": {"version": "2.0.0"}}}, "d": {"version": "3.0.0", "dev": True}}}
    write(tmp_path / "package-lock.json", json.dumps(lock))
    assert parse_package_lock(str(tmp_path / "package-lock.json")) == [("npm", "a", "1.0.0"), ("npm", "b", "2.0.0")]


def test_pip_requirements_only_pinned_lines_count(tmp_path):
    write(tmp_path / "requirements.txt", "# comment\nFlask==2.0.1\nrequests[security]==2.25.0  # pinned\nnumpy>=1.20\ngunicorn\n-r other.txt\ndjango == 3.2.0 ; python_version > '3'\n")
    assert parse_requirements(str(tmp_path / "requirements.txt")) == [("PyPI", "Flask", "2.0.1"), ("PyPI", "requests", "2.25.0"), ("PyPI", "django", "3.2.0")]


def test_pipfile_poetry_and_composer_locks(tmp_path):
    write(tmp_path / "Pipfile.lock", json.dumps({"default": {"flask": {"version": "==2.0.1"}}, "develop": {"pytest": {"version": "==7.0.0"}}}))
    assert parse_pipfile_lock(str(tmp_path / "Pipfile.lock")) == [("PyPI", "flask", "2.0.1")]
    write(tmp_path / "poetry.lock", '[[package]]\nname = "django"\nversion = "3.2.0"\n\n[[package]]\nname = "pytest"\nversion = "7.0.0"\ncategory = "dev"\n')
    assert parse_poetry_lock(str(tmp_path / "poetry.lock")) == [("PyPI", "django", "3.2.0")]
    write(tmp_path / "composer.lock", json.dumps({"packages": [{"name": "laravel/framework", "version": "v8.0.0"}]}))
    assert parse_composer_lock(str(tmp_path / "composer.lock")) == [("Packagist", "laravel/framework", "8.0.0")]


def test_lock_files_are_found_a_few_folders_down_but_never_inside_node_modules_or_a_virtualenv(tmp_path):
    for place in ("package-lock.json", "web/package-lock.json", "web/node_modules/x/package-lock.json", "api/.venv/requirements.txt", "api/requirements.txt", "a/b/c/d/package-lock.json"):
        write(tmp_path / place, "{}")
    found = sorted(p[len(str(tmp_path)) + 1:].replace("\\", "/") for p in find_lockfiles(str(tmp_path)))
    assert found == ["api/requirements.txt", "package-lock.json", "web/package-lock.json"]


def test_a_report_has_names_versions_and_the_folder_name_but_no_path(tmp_path):
    write(tmp_path / "frontend" / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {"node_modules/express": {"version": "4.17.1"}}}))
    write(tmp_path / "api" / "requirements.txt", "flask==2.0.1\n")
    report = read_libraries([str(tmp_path)])
    assert sorted(p["name"] for p in report["projects"]) == ["api", "frontend"]
    assert sorted(report["packages"]) == [["PyPI", "flask", "2.0.1"], ["npm", "express", "4.17.1"]]
    assert str(tmp_path) not in json.dumps(report) and report["truncated"] is False


def test_nothing_to_read_is_none_and_unreadable_or_strange_files_are_skipped(tmp_path):
    assert read_libraries([str(tmp_path)]) is None and read_libraries(["/no/such/folder"]) is None
    write(tmp_path / "package-lock.json", "not json at all")
    write(tmp_path / "x" / "requirements.txt", "evil name==1.0\nok==1.0;rm\n..\\..==1\nfine==2.0\n")
    report = read_libraries([str(tmp_path)])
    assert report["packages"] == [["PyPI", "ok", "1.0"], ["PyPI", "fine", "2.0"]]  # "ok==1.0;rm" is a version with a marker; a name with a space or dots is dropped


def test_a_huge_lock_file_is_not_opened_and_the_list_is_capped(tmp_path):
    write(tmp_path / "big" / "package-lock.json", "{}")
    assert read_libraries([str(tmp_path)], size=lambda p: 50_000_000) is None
    many = {"lockfileVersion": 3, "packages": {f"node_modules/p{i}": {"version": "1.0.0"} for i in range(MAX_PACKAGES + 50)}}
    write(tmp_path / "many" / "package-lock.json", json.dumps(many))
    report = read_libraries([str(tmp_path / "many")])
    assert len(report["packages"]) == MAX_PACKAGES and report["truncated"] is True


def test_compose_folders_come_from_container_labels_only_when_they_look_like_paths():
    class Docker:
        labels = {"web": {COMPOSE_DIR_LABEL: "/srv/app"}, "db": {COMPOSE_DIR_LABEL: "/srv/app"}, "x": {COMPOSE_DIR_LABEL: "relative"}, "y": {}}

        def inspect(self, name):
            if name == "gone":
                raise OSError("disappeared")
            return ContainerInfo(labels=self.labels.get(name, {}), running=True, restarting=False, health=None, name=name)

    assert compose_folders(Docker(), ["web", "db", "x", "y", "gone"]) == ["/srv/app"]


def test_the_list_is_sent_now_and_then_and_a_failure_never_breaks_a_cycle():
    clock = [0.0]
    reporter = LibrariesReporter(lambda: {"projects": [], "packages": [], "truncated": False}, lambda: clock[0])
    assert reporter.read() is not None and reporter.read() is None
    clock[0] = REPORT_EVERY_SEC + 1
    assert reporter.read() is not None

    def boom():
        raise RuntimeError("x")

    assert LibrariesReporter(boom, lambda: 0.0).read() is None


def test_the_payload_carries_the_libraries_only_when_there_are_some():
    from datetime import datetime, timezone

    from collector.metrics import SystemMetrics
    from collector.site_check import SiteCheck

    now = datetime(2026, 11, 5, tzinfo=timezone.utc)
    metrics = SystemMetrics(**{f: 1.0 for f in SystemMetrics.__dataclass_fields__})
    check = SiteCheck(**{f: None for f in SiteCheck.__dataclass_fields__})
    assert "libraries" not in build_payload(now, metrics, check)
    assert build_payload(now, metrics, check, libraries={"packages": [["npm", "a", "1.0.0"]]})["libraries"]["packages"] == [["npm", "a", "1.0.0"]]
