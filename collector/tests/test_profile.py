"""Learning how the app is deployed, once, and writing runbooks that only root can write and that nothing from outside can change."""

import json
import os

import pytest
from collector import deploy as deploys
from collector.actions import ContainerInfo
from collector.profile import (
    LAST_GOOD,
    Git,
    Project,
    RunbooksReporter,
    apply,
    deploy_entries,
    describe,
    discover_projects,
    learn,
    plan_runbooks,
    read_git,
    read_report,
    safe_name,
    sudo_lines,
)

COMPOSE = ("/usr/bin/docker", "compose")


def project(**kw):
    base = dict(name="shop", folder="/srv/shop", files=["/srv/shop/docker-compose.yml"], services={"web": "shop-web-1", "db": "shop-db-1"}, owner="deploy", git=Git("main", "abc1234def", False))
    return Project(**{**base, **kw})


# ---- learning

class Docker:
    def __init__(self, labels):
        self.labels = labels

    def inspect(self, name):
        if name == "gone":
            raise OSError("x")
        return ContainerInfo(labels=self.labels.get(name, {}), running=True, restarting=False, health=None, name=name)


def labels(project="shop", folder="/srv/shop", service="web", files="/srv/shop/docker-compose.yml"):
    return {"com.docker.compose.project": project, "com.docker.compose.project.working_dir": folder, "com.docker.compose.service": service, "com.docker.compose.project.config_files": files}


def test_the_compose_project_is_learned_from_the_container_labels_with_its_git_state_and_owner():
    docker = Docker({"shop-web-1": labels(), "shop-db-1": labels(service="db"), "loner": {}})
    answers = {"rev-parse --is-inside-work-tree": "true", "rev-parse --abbrev-ref HEAD": "main", "rev-parse HEAD": "a" * 40, "status --porcelain --untracked-files=no": " M app.py"}

    def run(args):
        key = " ".join(args[args.index("-C") + 2:])
        return (0, answers[key])

    [found] = discover_projects(docker, ["shop-web-1", "shop-db-1", "loner", "gone"], run, lambda p: True, lambda p: "deploy")
    assert (found.name, found.folder, found.owner, found.services) == ("shop", "/srv/shop", "deploy", {"web": "shop-web-1", "db": "shop-db-1"})
    assert found.files == ["/srv/shop/docker-compose.yml"] and found.git == Git("main", "a" * 40, True)


def test_a_folder_that_is_not_a_git_repository_is_said_so_and_a_detached_head_has_no_branch():
    assert read_git("/srv/x", lambda args: (128, "")) is None
    answers = iter([(0, "true"), (0, "HEAD"), (0, "c" * 40), (0, "")])
    assert read_git("/srv/x", lambda args: next(answers)).branch == ""


def test_labels_that_are_not_plain_are_not_trusted():
    docker = Docker({"a": labels(folder="relative/path"), "b": labels(service="bad name;rm"), "c": labels(project="p", folder="/srv/p")})
    found = discover_projects(docker, ["a", "b", "c"], lambda a: (1, ""), lambda p: True, lambda p: "root")
    assert [p.name for p in found] == ["p"]


@pytest.mark.parametrize("raw,clean", [("shop", "shop"), ("My Shop!", "My-Shop"), ("../../etc", "etc"), ("", "app"), ("x" * 100, "x" * 50)])
def test_a_project_name_becomes_a_plain_name(raw, clean):
    assert safe_name(raw) == clean


# ---- the runbooks

def test_the_whole_app_has_a_redeploy_that_remembers_the_running_commit_and_a_rollback_that_goes_back_to_it():
    app, web, db = plan_runbooks(project(), COMPOSE)
    assert (app.target, app.kind, app.verify) == ("app-shop", "app", ["shop-db-1", "shop-web-1"])
    redeploy, rollback = app.scripts["redeploy"], app.scripts["rollback"]
    assert "cd /srv/shop" in redeploy and "git checkout -q main" in redeploy and f"git rev-parse HEAD > {LAST_GOOD}" in redeploy and "git pull --ff-only" in redeploy
    assert "uncommitted changes" in redeploy and "/usr/bin/docker compose -f /srv/shop/docker-compose.yml up -d --build" in redeploy
    assert f'PREV="$(cat {LAST_GOOD})"' in rollback and 'git checkout --detach "$PREV"' in rollback and "no earlier version is known" in rollback
    assert redeploy.startswith("#!/bin/sh\n") and "set -eu" in redeploy
    assert app.commands["redeploy"][-1] == "docker compose up -d --build" and "git pull --ff-only" in app.commands["redeploy"]


def test_each_service_can_be_redeployed_on_its_own_and_is_named_like_its_container():
    _, web, db = plan_runbooks(project(), COMPOSE)
    assert (web.target, web.kind, sorted(web.scripts)) == ("shop-db-1", "service", ["redeploy"]) or (db.target, db.kind) == ("shop-web-1", "service")
    both = {rb.target: rb for rb in (web, db)}
    assert "up -d --build web" in both["shop-web-1"].scripts["redeploy"] and "rollback" not in both["shop-web-1"].scripts


def test_without_git_there_is_no_pull_and_no_rollback_because_nothing_remembers_the_earlier_version():
    app = plan_runbooks(project(git=None), COMPOSE)[0]
    assert "git" not in app.scripts["redeploy"].replace("#", "") .split("set -eu")[1] and "rollback" not in app.scripts


def test_a_path_with_odd_characters_is_quoted_so_it_cannot_become_a_command():
    app = plan_runbooks(project(folder="/srv/my shop; rm -rf /", files=["/srv/my shop/a b.yml"]), COMPOSE)[0]
    assert "cd '/srv/my shop; rm -rf /'" in app.scripts["redeploy"] and "-f '/srv/my shop/a b.yml'" in app.scripts["redeploy"]


def test_the_old_docker_compose_program_is_used_when_there_is_no_plugin():
    app = plan_runbooks(project(), ("/usr/local/bin/docker-compose",))[0]
    assert "/usr/local/bin/docker-compose -f /srv/shop/docker-compose.yml up -d --build" in app.scripts["redeploy"] and app.commands["redeploy"][-1] == "docker-compose up -d --build"


def test_learn_picks_the_compose_program_from_what_is_installed():
    docker = Docker({"shop-web-1": labels()})
    projects, runbooks = learn(docker, ["shop-web-1"], lambda a: (0, "") if "version" in a else (1, ""), docker="/usr/bin/docker", plugin=None, exists=lambda p: True, owner=lambda p: "root")
    assert projects and runbooks[0].commands["redeploy"][-1] == "docker compose up -d --build"
    _, legacy = learn(docker, ["shop-web-1"], lambda a: (1, ""), docker="/usr/bin/docker", plugin=False, exists=lambda p: True, owner=lambda p: "root")
    assert "docker-compose" in legacy[0].commands["redeploy"][-1]


# ---- the files that are written

def test_the_collector_may_run_exactly_the_generated_scripts_as_the_owner_one_by_one_with_no_wildcard():
    runbooks = plan_runbooks(project(), COMPOSE)
    [line] = sudo_lines(runbooks, "/var/lib/watchdog-collector/runbooks")
    assert line.startswith("watchdog ALL=(deploy) NOPASSWD: /var/lib/watchdog-collector/runbooks/app-shop-redeploy.sh, ")
    assert "*" not in line and "app-shop-rollback.sh" in line and "shop-web-1-redeploy.sh" in line
    assert sudo_lines(plan_runbooks(project(owner="root"), COMPOSE)) == []  # root's own project needs no sudo
    assert sudo_lines(plan_runbooks(project(owner="bad user;x"), COMPOSE)) == []


def test_the_deploy_file_is_one_the_collector_already_accepts_and_names_what_must_be_running_again(tmp_path):
    runbooks = plan_runbooks(project(), COMPOSE)
    entries = deploy_entries(runbooks, "/usr/bin/sudo", "/var/lib/watchdog-collector/runbooks")
    assert entries["app-shop"]["redeploy"] == ["/usr/bin/sudo", "-n", "-u", "deploy", "/var/lib/watchdog-collector/runbooks/app-shop-redeploy.sh"]
    assert entries["app-shop"]["verify"] == ["shop-db-1", "shop-web-1"] and "verify" not in entries["shop-web-1"]
    # real scripts and a real sudo are needed for the collector's own checks: use files that exist
    script = tmp_path / "app-shop-redeploy.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(script, 0o755)
    sudo = tmp_path / "sudo"
    sudo.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(sudo, 0o755)
    path = tmp_path / "deploy.json"
    path.write_text(json.dumps({"app-shop": {"redeploy": [str(sudo), "-n", "-u", "deploy", str(script)], "verify": ["shop-web-1"], "timeout_sec": 900}}), encoding="utf-8")
    if os.name == "posix":
        config = deploys.load(str(path))
        assert config.entries["app-shop"].verify == ("shop-web-1",) and config.problems == {}


def test_the_deploy_file_refuses_a_verify_list_that_is_not_plain_names(tmp_path):
    script = tmp_path / "x.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(script, 0o755)
    path = tmp_path / "deploy.json"
    path.write_text(json.dumps({"app": {"redeploy": [str(script)], "verify": ["ok", "bad name;rm"]}}), encoding="utf-8")
    if os.name == "posix":
        assert "verify must be a list" in deploys.load(str(path)).problems["app"]


def test_nothing_is_written_unless_running_as_root(tmp_path):
    runbooks = plan_runbooks(project(), COMPOSE)
    with pytest.raises(PermissionError):
        apply([project()], runbooks, runbook_dir=str(tmp_path / "rb"), profile_path=str(tmp_path / "p.json"), deploy_path=str(tmp_path / "d.json"), sudoers_path=str(tmp_path / "s"), is_root=lambda: False)
    assert not (tmp_path / "rb").exists()


def test_the_scripts_the_deploy_file_the_sudoers_file_and_the_profile_are_written_and_old_scripts_are_removed(tmp_path):
    runbook_dir = tmp_path / "rb"
    runbook_dir.mkdir()
    (runbook_dir / "old-redeploy.sh").write_text("#!/bin/sh\necho old\n", encoding="utf-8")
    runbooks = plan_runbooks(project(), COMPOSE)
    checked = []
    done = apply(
        [project()], runbooks, runbook_dir=str(runbook_dir), profile_path=str(tmp_path / "state" / "profile.json"), deploy_path=str(tmp_path / "etc" / "deploy.json"),
        sudoers_path=str(tmp_path / "sudoers"), sudo="/usr/bin/sudo", is_root=lambda: True, run=lambda a: checked.append(a) or (0, ""), chown=False,
    )
    assert done == {"scripts": 4, "runbooks": 3, "sudoers_lines": 1}
    assert sorted(os.listdir(runbook_dir)) == ["app-shop-redeploy.sh", "app-shop-rollback.sh", "shop-db-1-redeploy.sh", "shop-web-1-redeploy.sh"]  # the old one is gone
    if os.name == "posix":
        assert all(os.stat(runbook_dir / f).st_mode & 0o022 == 0 for f in os.listdir(runbook_dir))  # nobody but the owner can write a script
    assert checked[0][:2] == ["visudo", "-cf"] and (tmp_path / "sudoers").exists() and not (tmp_path / "sudoers.new").exists()
    assert json.loads((tmp_path / "etc" / "deploy.json").read_text(encoding="utf-8"))["app-shop"]["verify"]


def test_a_sudoers_file_that_visudo_refuses_is_never_installed(tmp_path):
    runbooks = plan_runbooks(project(), COMPOSE)
    with pytest.raises(ValueError):
        apply([project()], runbooks, runbook_dir=str(tmp_path / "rb"), profile_path=str(tmp_path / "p.json"), deploy_path=str(tmp_path / "d.json"), sudoers_path=str(tmp_path / "sudoers"),
              sudo="/usr/bin/sudo", is_root=lambda: True, run=lambda a: (1, "syntax error"), chown=False)
    assert not (tmp_path / "sudoers").exists() and not (tmp_path / "sudoers.new").exists()


# ---- what the dashboard is shown

def test_the_saved_profile_has_names_and_commands_in_words_and_no_full_path():
    prj = project()
    text = json.dumps(describe(plan_runbooks(prj, COMPOSE), [prj]))
    assert "/srv/shop" not in text and '"folder": "shop"' in text and "git pull --ff-only" in text and "abc1234d" in text and "abc1234def" not in text


def test_the_report_reads_the_saved_profile_and_is_sent_now_and_then(tmp_path):
    prj = project()
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(describe(plan_runbooks(prj, COMPOSE), [prj])), encoding="utf-8")
    report = read_report(str(path))
    assert [r["target"] for r in report["runbooks"]] == ["app-shop", "shop-db-1", "shop-web-1"]
    assert read_report(str(tmp_path / "missing.json")) is None
    path.write_text("not json", encoding="utf-8")
    assert read_report(str(path)) is None
    clock = [0.0]
    reporter = RunbooksReporter(lambda: {"runbooks": []}, lambda: clock[0])
    assert reporter.read() is not None and reporter.read() is None


# ---- what is already set up on the server: the env file, the web server in front, the owner's own deploy commands

class DockerWithImages(Docker):
    def __init__(self, labels, images):
        super().__init__(labels)
        self.images = images

    def inspect(self, name):
        info = super().inspect(name)
        return ContainerInfo(labels=info.labels, running=True, restarting=False, health=None, name=name, image=self.images.get(name, ""))


def test_the_env_file_and_the_web_server_in_front_are_learned_from_the_labels_and_the_image():
    env = {"com.docker.compose.project.environment_file": "/srv/shop/.env.production,relative.env,/srv/shop/missing.env"}
    docker = DockerWithImages(
        {"shop-web-1": {**labels(), **env}, "shop-nginx-1": {**labels(service="nginx"), **env}, "shop-edge-1": {**labels(service="edge"), **env}},
        {"shop-edge-1": "traefik:v3.1", "shop-web-1": "shop-web"},
    )
    [found] = discover_projects(docker, ["shop-web-1", "shop-nginx-1", "shop-edge-1"], lambda a: (1, ""), lambda p: True, lambda p: "deploy",
                                is_file=lambda f: f.endswith(".production"), own=lambda folder, owner: {})
    assert found.env_files == ["/srv/shop/.env.production"] and found.proxies == ["edge", "nginx"]


def test_after_a_rebuild_the_web_server_in_front_is_restarted_so_it_finds_the_new_containers():
    p = project(services={"web": "shop-web-1", "nginx": "shop-nginx-1"}, proxies=["nginx"], env_files=["/srv/shop/.env.production"])
    app, nginx, web = plan_runbooks(p, COMPOSE)
    words = "/usr/bin/docker compose --env-file /srv/shop/.env.production -f /srv/shop/docker-compose.yml"
    redeploy = app.scripts["redeploy"]
    assert redeploy.index(f"{words} up -d --build") < redeploy.index(f"{words} restart nginx")
    assert f"{words} restart nginx" in app.scripts["rollback"]
    assert app.commands["redeploy"][-2:] == ["docker compose --env-file .env.production up -d --build", "docker compose --env-file .env.production restart nginx (so it finds the new containers)"]
    # Rebuilding a service behind it changes its address too; rebuilding the web server itself needs nothing more.
    assert "restart nginx" in web.scripts["redeploy"] and "compose.yml restart" not in nginx.scripts["redeploy"]


def test_without_a_web_server_in_front_nothing_extra_is_restarted():
    app = plan_runbooks(project(), COMPOSE)[0]
    assert "compose.yml restart" not in app.scripts["redeploy"] and app.commands["redeploy"][-1] == "docker compose up -d --build"


def test_the_owners_own_deploy_and_rollback_commands_are_used_instead_of_the_templates():
    from collector.profile import OwnCommand

    own = {"redeploy": OwnCommand("./scripts/deploy.sh", "your own scripts/deploy.sh"), "rollback": OwnCommand("make rollback", "your own Makefile: make rollback")}
    app = plan_runbooks(project(own=own, proxies=["nginx"], services={"web": "shop-web-1", "nginx": "shop-nginx-1"}), COMPOSE)[0]
    redeploy = app.scripts["redeploy"]
    assert "./scripts/deploy.sh" in redeploy and "git pull" not in redeploy and "up -d --build" not in redeploy
    assert f"git rev-parse HEAD > {LAST_GOOD} || true" in redeploy and redeploy.index("./scripts/deploy.sh") < redeploy.index("restart nginx")
    assert app.commands["redeploy"][1] == "your own scripts/deploy.sh"
    assert "make rollback" in app.scripts["rollback"] and "git checkout" not in app.scripts["rollback"]


def _stat(mode, uid=1000):
    return type("St", (), {"st_mode": mode, "st_uid": uid})()


def test_the_owners_own_commands_are_found_and_unsafe_files_are_not_used():
    from collector.profile import find_own_commands

    REG = 0o100000
    files = {
        "/srv/shop/scripts/deploy.sh": _stat(REG | 0o755),
        "/srv/shop/rollback.sh": _stat(REG | 0o666),  # anybody may change it: not used
        "/srv/shop/Makefile": _stat(REG | 0o644),
    }

    def lstat(path):
        if path in files:
            return files[path]
        raise FileNotFoundError(path)

    found = find_own_commands("/srv/shop", "deploy", lstat=lstat, read=lambda p: "build:\n\tdocker build .\nrollback:\n\t./back.sh\nX := 1\n", user_of=lambda uid: "deploy")
    assert found["redeploy"].line == "./scripts/deploy.sh" and found["rollback"].line == "make rollback"
    # Not executable: run with sh. Owned by somebody else: not used.
    files["/srv/shop/scripts/deploy.sh"] = _stat(REG | 0o644)
    assert find_own_commands("/srv/shop", "deploy", lstat=lstat, read=lambda p: "", user_of=lambda uid: "deploy")["redeploy"].line == "sh ./scripts/deploy.sh"
    assert find_own_commands("/srv/shop", "deploy", lstat=lstat, read=lambda p: "", user_of=lambda uid: "mallory") == {}
    # A variable named deploy (deploy := x) is not a target.
    assert "redeploy" not in find_own_commands("/srv/x", "deploy", lstat=lambda p: files["/srv/shop/Makefile"] if p.endswith("Makefile") else (_ for _ in ()).throw(FileNotFoundError()), read=lambda p: "deploy := yes\n", user_of=lambda uid: "deploy")


def _fs(files, texts=None):
    """A tiny file system for find_own_commands: path -> stat, and the text of the ones that are read."""
    def lstat(path):
        if path in files:
            return files[path]
        raise FileNotFoundError(path)

    return dict(lstat=lstat, read=lambda p: (texts or {}).get(p, ""), user_of=lambda uid: "deploy", home_of=lambda owner: "/home/deploy", real=lambda p: p)


def test_a_command_named_after_the_folder_is_the_owners_deploy_command():
    from collector.profile import find_own_commands

    REG = 0o100000
    found = find_own_commands("/home/deploy/production", "deploy", **_fs({"/usr/local/bin/deploy-production": _stat(REG | 0o755, 0)}))
    assert found["redeploy"].line == "/usr/local/bin/deploy-production" and "deploy-production" in found["redeploy"].shown
    # In the owner's own ~/bin it is found too, and it wins over a deploy.sh in the folder.
    found = find_own_commands("/home/deploy/production", "deploy", **_fs({
        "/home/deploy/bin/deploy-production": _stat(REG | 0o755), "/home/deploy/production/deploy.sh": _stat(REG | 0o755),
    }))
    assert found["redeploy"].line == "/home/deploy/bin/deploy-production"
    # Not executable, or anybody may change it: not used.
    assert find_own_commands("/home/deploy/production", "deploy", **_fs({"/usr/local/bin/deploy-production": _stat(REG | 0o644, 0)})) == {}
    assert find_own_commands("/home/deploy/production", "deploy", **_fs({"/usr/local/bin/deploy-production": _stat(REG | 0o777, 0)})) == {}


def test_an_alias_or_a_function_in_the_shell_files_is_run_through_that_shell():
    from collector.profile import find_own_commands

    REG = 0o100000
    rc = {"/home/deploy/.bashrc": _stat(REG | 0o644)}
    alias = "alias deploy-production='cd ~/production && git fetch origin main && git reset --hard FETCH_HEAD && docker compose up -d --build'"
    found = find_own_commands("/home/deploy/production", "deploy", **_fs(rc, {"/home/deploy/.bashrc": "# mine" + chr(10) + alias + chr(10)}))
    assert found["redeploy"].line == "HOME=/home/deploy bash -ic deploy-production" and found["redeploy"].shown == "your own command deploy-production (from ~/.bashrc)"
    function = "deploy-production() {" + chr(10) + "  docker compose up -d --build" + chr(10) + "}"
    found = find_own_commands("/home/deploy/production", "deploy", **_fs({"/home/deploy/.profile": _stat(REG | 0o644)}, {"/home/deploy/.profile": function}))
    assert found["redeploy"].line == "HOME=/home/deploy bash -lic deploy-production"
    # Another name, or a file somebody else may change, is not used.
    other = find_own_commands("/home/deploy/production", "deploy", **_fs(rc, {"/home/deploy/.bashrc": "alias deploy-staging='x'"}))
    assert other == {}
    assert find_own_commands("/home/deploy/production", "deploy", **_fs({"/home/deploy/.bashrc": _stat(REG | 0o666)}, {"/home/deploy/.bashrc": alias})) == {}


def test_a_folder_with_an_odd_name_gives_no_command_name():
    from collector.profile import find_own_commands

    REG = 0o100000
    assert find_own_commands("/srv/my app", "deploy", **_fs({"/usr/local/bin/deploy-my app": _stat(REG | 0o755, 0)})) == {}
