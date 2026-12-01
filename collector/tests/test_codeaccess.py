"""Reading the website's code: only inside the project folders, never the files that hold secrets, always cut and cleaned."""

import os

import httpx
import pytest
from collector import codeaccess
from collector.codeaccess import MAX_MATCHES, MAX_READ_LINES, Refused, answer, choose_root, resolve
from collector.codepoller import CodeReadApi, handle_one


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("import os\n\nDB = os.environ['DB_URL']\npassword = 'hunter2hunter2'\nprint('hello')\n", encoding="utf-8")
    (root / "docker-compose.yml").write_text("services:\n  web:\n    environment:\n      API_TOKEN: sk-abcdefghijklmnop1234567890\n      MODE: prod\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=topsecretvalue\n", encoding="utf-8")
    (root / "key.pem").write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "node_modules" / "x" / "index.js").write_text("hunter needle\n", encoding="utf-8")
    (root / "logo.png").write_bytes(b"\x89PNG\x00\x00")
    (root / "data.bin").write_bytes(b"abc\x00def")
    (root / "package-lock.json").write_text("{}", encoding="utf-8")
    return str(root)


def ask(project, **request):
    return answer(request, [project])


# ---- where it may read

@pytest.mark.parametrize("path", ["../outside.txt", "src/../../x", "/etc/passwd", "src\\..\\x", "a\x00b", "x" * 400])
def test_a_path_that_leaves_the_project_folder_is_refused(project, path):
    result = ask(project, action="read", path=path)
    assert result["ok"] is False and "error" in result


def test_an_absolute_path_is_read_inside_the_project_not_from_the_machine(project):
    result = ask(project, action="read", path="/etc/hosts")
    assert result["ok"] is False and "no such file" in result["error"]  # "/etc/hosts" became shop/etc/hosts, which does not exist


@pytest.mark.skipif(os.name != "posix", reason="symbolic links need a POSIX system")
def test_a_link_that_leads_out_of_the_folder_is_refused(project, tmp_path):
    (tmp_path / "secret.txt").write_text("outside", encoding="utf-8")
    os.symlink(str(tmp_path / "secret.txt"), os.path.join(project, "src", "link.txt"))
    result = ask(project, action="read", path="src/link.txt")
    assert result["ok"] is False and "outside the project folder" in result["error"]


def test_resolve_refuses_a_real_path_outside_even_when_it_looks_inside(project):
    with pytest.raises(Refused):
        resolve(project, "src/x", realpath=lambda p: "/elsewhere/x" if p.endswith("x") else p)


@pytest.mark.parametrize("path", [".env", ".env.production", "key.pem", ".git/config", "src/../.env", "id_rsa", "credentials.json", "db.sqlite", "secrets.yml"])
def test_files_that_hold_secrets_are_never_shown(project, path):
    result = ask(project, action="read", path=path)
    assert result["ok"] is False and ("not shown" in result["error"] or "go up" in result["error"]) and "topsecretvalue" not in str(result)


def test_binary_big_and_lock_files_are_not_read(project):
    with open(os.path.join(project, "blob"), "wb") as handle:
        handle.write(b"abc\x00def")
    assert "not a text file" in ask(project, action="read", path="blob")["error"]
    assert "not shown" in ask(project, action="read", path="data.bin")["error"]
    assert ask(project, action="read", path="logo.png")["ok"] is False
    assert "lock files" in ask(project, action="read", path="package-lock.json")["error"]
    big = os.path.join(project, "big.txt")
    with open(big, "w", encoding="utf-8") as handle:
        handle.write("x" * 250_000)
    assert "too big" in ask(project, action="read", path="big.txt")["error"]


# ---- what it returns

def test_a_file_is_returned_with_line_numbers_and_secrets_hidden(project):
    result = ask(project, action="read", path="src/app.py")
    assert result["ok"] and result["lines"] == 5 and result["more"] is False
    assert "    3  DB = os.environ['DB_URL']" in result["text"]
    assert "hunter2hunter2" not in result["text"] and "[secret]" in result["text"]


def test_a_secret_written_into_a_compose_file_is_hidden_but_the_rest_is_shown(project):
    text = ask(project, action="read", path="docker-compose.yml")["text"]
    assert "sk-abcdefghijklmnop1234567890" not in text and "MODE: prod" in text and "[secret]" in text


def test_a_long_file_is_returned_in_pieces_from_the_line_asked_for(project):
    long = os.path.join(project, "long.py")
    with open(long, "w", encoding="utf-8") as handle:
        handle.write("\n".join(f"line {i}" for i in range(1, 1000)))
    first = ask(project, action="read", path="long.py")
    assert first["more"] is True and first["text"].count("\n") + 1 == MAX_READ_LINES
    later = ask(project, action="read", path="long.py", start=900)
    assert "  900  line 900" in later["text"] and later["from_line"] == 900


def test_a_folder_is_listed_without_secrets_hidden_folders_or_node_modules(project):
    entries = ask(project, action="list")["entries"]
    assert "src/" in entries and "docker-compose.yml" in entries and "app.py" not in entries
    assert ".env" not in entries and "key.pem" not in entries and "node_modules/" not in entries and "logo.png" not in entries
    assert ask(project, action="list", path="src")["entries"] == ["app.py"]


def test_a_search_finds_lines_in_text_files_only_and_hides_secrets(project):
    found = ask(project, action="search", query="DB_URL")["matches"]
    assert found == ["src/app.py:3: DB = os.environ['DB_URL']"]
    secret = ask(project, action="search", query="hunter2")["matches"]
    assert secret and "hunter2hunter2" not in str(secret)
    assert ask(project, action="search", query="needle")["matches"] == []  # inside node_modules: not searched
    assert ask(project, action="search", query="topsecretvalue")["matches"] == []  # .env: not searched


@pytest.mark.parametrize("query", ["", "a", "x" * 200, "ab\x00cd"])
def test_a_search_text_must_be_plain_and_a_sensible_length(project, query):
    assert ask(project, action="search", query=query)["ok"] is False


def test_a_search_is_capped(project):
    with open(os.path.join(project, "many.txt"), "w", encoding="utf-8") as handle:
        handle.write("\n".join("needle here" for _ in range(200)))
    result = ask(project, action="search", query="needle here")
    assert len(result["matches"]) == MAX_MATCHES


# ---- which project

def test_the_project_is_the_only_one_or_the_one_named_and_never_guessed_between():
    assert choose_root(["/srv/shop"], None) == "/srv/shop"
    assert choose_root(["/srv/shop", "/srv/blog"], "blog") == "/srv/blog"
    with pytest.raises(Refused, match="say which one"):
        choose_root(["/srv/shop", "/srv/blog"], None)
    with pytest.raises(Refused, match="no project folder named"):
        choose_root(["/srv/shop"], "other")
    with pytest.raises(Refused, match="knows no project folder"):
        choose_root([], None)


def test_an_unknown_action_and_a_failure_are_answered_not_raised(project):
    assert ask(project, action="delete", path="x")["ok"] is False
    assert answer({"action": "read", "path": 5}, [project])["ok"] is False


# ---- the poller

def api_with(handler):
    return CodeReadApi("http://api", "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_a_waiting_request_is_answered_and_the_answer_is_sent_back(project):
    sent = []

    def handler(request):
        if request.url.path == "/code-reads/next":
            return httpx.Response(200, json={"request": {"id": "r1", "action": "read", "path": "src/app.py"}})
        sent.append((request.url.path, request.read()))
        return httpx.Response(200, json={"ok": True})

    assert handle_one(api_with(handler), lambda: [project]) is True
    assert sent[0][0] == "/code-reads/r1/result" and b"DB_URL" in sent[0][1] and b"hunter2hunter2" not in sent[0][1]


def test_no_request_or_a_strange_one_does_nothing(project):
    assert handle_one(api_with(lambda r: httpx.Response(200, json={"request": None})), lambda: [project]) is False
    assert handle_one(api_with(lambda r: httpx.Response(200, json={"request": {"id": "r", "action": "rm -rf"}})), lambda: [project]) is False
    assert handle_one(api_with(lambda r: httpx.Response(500)), lambda: [project]) is False
    assert handle_one(api_with(lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))), lambda: [project]) is False


def test_the_module_has_no_way_to_run_or_write_anything():
    source = open(codeaccess.__file__, encoding="utf-8").read()
    for word in ("subprocess", "os.system", "exec(", "eval(", "open(path, \"w", "os.remove", "shutil"):
        assert word not in source
