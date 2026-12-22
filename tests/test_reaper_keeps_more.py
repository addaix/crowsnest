"""Ways the reaper read unlanded work as somebody else's, or as nobody's, and closed it.

Each test makes the work for real, in a synthetic repository, and tells the session's side
of it as a transcript would: which command, in which folder, when, and when it returned.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime, timezone

import pytest

from crowsnest import guard, ownwork
from crowsnest.config import GuardSettings
from crowsnest.registry import LiveSession

HOUR = 3600.0


@pytest.fixture
def git_env(monkeypatch):
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def _git(*args, cwd):
    done = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def _checkout(tmp_path, name):
    """A checkout on ``main``, pushed, with a file and a folder in it."""
    here, remote = tmp_path / name, tmp_path / f"{name}.git"
    _git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    _git("init", "-q", "-b", "main", str(here), cwd=tmp_path)
    (here / "docs").mkdir()
    (here / "docs" / "i.md").write_text("i\n")
    (here / "a.py").write_text("a = 1\n")
    _git("add", ".", cwd=here)
    _git("commit", "-qm", "first", cwd=here)
    _git("remote", "add", "origin", str(remote), cwd=here)
    _git("push", "-q", "-u", "origin", "main", cwd=here)
    return here


@pytest.fixture
def repo(tmp_path, git_env):
    return _checkout(tmp_path, "work")


class Told:
    """A session's transcript, one call at a time; every call says when it returned."""

    def __init__(self, tmp_path, cwd):
        self.tmp_path, self.cwd, self.records, self.now = tmp_path, cwd, [], time.time()
        self._add(0, type="user", message={"role": "user", "content": "do it"})

    @staticmethod
    def prs(slug, branch):
        return []

    def _add(self, at, **record):
        stamp = datetime.fromtimestamp(self.now + at, timezone.utc).isoformat()
        self.records.append({"timestamp": stamp, "cwd": str(self.cwd), **record})

    def call(self, tool, *, at=0.0, took=1.0, result="ok", **given):
        """One tool call, ``at`` seconds from now, that returned ``took`` later."""
        name = f"c{len(self.records)}"
        use = {"type": "tool_use", "id": name, "name": tool, "input": given}
        self._add(at, type="assistant", message={"role": "assistant", "content": [use]})
        if took is not None:
            came = {"type": "tool_result", "tool_use_id": name, "content": result}
            self._add(at + took, type="user", message={"role": "user", "content": [came]})
        return self

    def sh(self, command, **how):
        return self.call("Bash", command=command, **how)

    @property
    def transcript(self):
        path = self.tmp_path / "t" / "sid.jsonl"
        path.parent.mkdir(exist_ok=True)
        records = sorted(self.records, key=lambda r: r["timestamp"])
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def session(self, **kw):
        given = {
            "pid": 1, "session_id": "sid", "name": "w", "cwd": str(self.cwd),
            "kind": "interactive", "status": "idle", "waiting_for": "",
            "status_since": self.now, "started_at": self.now - HOUR,
            "remote_control": False, "version": "2", "transcript": str(self.transcript),
        }  # fmt: skip
        return LiveSession(**{**given, **kw})

    def why(self):
        """Why its unlanded work keeps it; ``None`` when the reaper may close it."""
        ctx = guard.ReapContext(
            settings=GuardSettings(),
            prs=self.prs,
            touched_cache=self.tmp_path / "touched",
        )
        return guard.check_nothing_unlanded(self.session(), ctx)


@pytest.fixture
def told(repo, tmp_path):
    return Told(tmp_path, repo)


def _written_at(path, text, when):
    path.write_text(text)
    os.utime(path, (when, when))


# A file and its folder ------------------------------------------------------------------


def test_a_redirect_after_a_cd_on_an_earlier_line_is_its_file(repo, told):
    (repo / "docs" / "r.txt").write_text("hi\n")
    told.sh("cd docs\necho hi > r.txt")
    assert "r.txt" in told.why()


@pytest.mark.parametrize(
    "target",
    ["'docs/my r.txt'", '"docs/my r.txt"', r"docs/my\ r.txt", 'docs/"my r.txt"'],
)
def test_a_redirect_to_a_name_with_a_space_is_its_file(repo, told, target):
    (repo / "docs" / "my r.txt").write_text("hi\n")
    told.sh(f"echo hi > {target}")
    assert "my r.txt" in told.why()


@pytest.mark.parametrize("line", ["cd {}\npython3 fix.py", "cd {} && ls\npython3 fix.py"])
def test_a_script_run_after_a_cd_of_its_own_line_writes_there(tmp_path, repo, told, line):
    other = _checkout(tmp_path, "other")
    (other / "a.py").write_text("a = 2\n")
    told.sh(line.format(other))
    assert str(other) in told.why()


def test_a_checkout_reached_by_a_relative_path_is_looked_at(tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    (other / "a.py").write_text("a = 2\n")
    told.sh("cd ../other && sed -i s/1/2/ a.py")
    assert str(other) in told.why()


# What writes ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "./gen.sh",
        "gofmt -w .",
        "yq -i '.a = 1' a.py",
        "sed --in-place s/1/2/ a.py",
        "perl -p -i -e s/1/2/ a.py",
        "for f in *.py; do ./fix.sh $f; done",
        "./gen &> a.py",
        "sleep 1; terraform fmt",
        # a `>` just before a closing quote opens no redirect
        'echo "a >" && python3 gen.py && echo " b"',
        "echo 'Old >' ; npm run fmt ; echo ' New'",
        "env X=1 ./gen.sh",
        "env -u KEY terraform fmt",
        "case $1 in fmt) ./gen.sh;; esac",
        "awk -i inplace '{print 2}' a.py",
        "sed 'w a.py' b.txt",
        "sed -n 's/1/2/w a.py' b.txt",
        "xxd -r -p dump.hex a.py",
        "curl -#O localhost/a.py",
        "gh gist clone 12",
        "gh issue develop 3 --checkout",
        "timeout 60 ./gen.sh",
        "s=$(./gen.sh)",
        "(./gen.sh)",
        'gh pr comment 3 --body "first\nsecond" && ./gen.sh',
        "bash <<'EOF'\n./gen.sh\nEOF",
    ],
)
def test_a_file_changed_while_an_unknown_command_ran_is_its_own(repo, told, command):
    _written_at(repo / "a.py", "a = 2\n", told.now + 5)
    told.sh(command, took=10)
    assert "a.py" in told.why()


@pytest.mark.parametrize(
    "command",
    [
        "sleep 30",
        "git status && git log --oneline",
        "gh pr checks 3 --watch",
        "sed -n 1,20p a.py | awk '{print $1}'",
        "until git fetch; do sleep 5; done",
        "curl -s localhost:8000/health",
        "echo waiting",
        "# only a comment",
        'for i in 1 2; do s=$(gh pr view 3 -q .state); [ "$s" = MERGED ] && break; sleep 30; done',
        "i=0; while [ $i -lt 9 ]; do i=$((i+1)); sleep 30; done",
        "x=1",
        "timeout 600 gh pr checks 3 --watch",
        "ssh host uptime",
        "docker ps",
        "tmux capture-pane -p -t x",
        "gh issue create -t x --body-file - <<'EOF'\nWhat it says today:\n./gen writes it\nEOF",
        'gh pr comment 3 --body "first line\nsecond line"',
        "rg -n 'a => b' docs",
        # a separator inside quotes separates nothing
        "gh pr checks 3 --watch --json name,state --jq '.[] | .state'",
        "until grep -qE 'done|failed' run.log; do sleep 5; done",
        "sleep 60; grep -E 'a|b' run.log",
        "git log --format='%h | %s' -5",
        "awk '{print $1; print $2}' a.py",
        "awk '$1 || $2 {print $2, $4 || $5}' a.py",
        "sed -n '1,5p;10p' a.py; sed 's|a|b|g' a.py",
        "until [ \"$(curl -s -o /dev/null -w '%{http_code}' localhost:8000)\" = 200 ]; do sleep 2; done",
        "while :; do sleep 5; done",
        "while ((n++ < 30)); do sleep 5; done",
        "docker compose logs -f",
        "read -r x; let i++; ((i++))",
        "sort -u a.py | uniq -c | head; find . -name '*.py' -newer a.py",
        "grep -o a a.py; id; nproc",
        ". .venv/bin/activate && sleep 30",
        'gh pr close 3 -c "text"',
    ],
)
def test_a_file_someone_else_changed_while_it_looked_or_waited_is_not(
    repo, told, command
):
    _written_at(repo / "a.py", "a = 2\n", told.now + 5)
    told.sh(command, took=10)
    assert told.why() is None


@pytest.mark.parametrize(
    "command",
    [
        "grep -E 'a|b' run.log | ./gen.sh",
        "sleep 1; # it's done\n./gen.sh",
        "sleep 1; # done\n./gen.sh",
        "echo 'a|b'; ./gen.sh",
        "(./gen.sh)",
        "((i++)); ./gen.sh",
        ". ./gen.sh",
        "source gen.sh",
        "curl -o a.py localhost:8000",
        "curl -s -o /dev/null localhost && ./gen.sh",
        "docker compose up",
        "docker compose run web ./gen.sh",
        "gh repo clone x/y",
        "sort -u docs -oa.py",
        """awk '{print | "tee a.py"}' docs/x""",
        """awk '{"./gen.sh" | getline x}' docs/x""",
        "awk '{print | cmd}' cmd=./gen docs/x",
        """awk '{print ($1 || $2) | "./gen"}' docs/x""",
        """awk '{print "\\"" $1 | "./gen"}' docs/x""",
        """awk '{print gensub(/;/,"",1) | "./gen"}' docs/x""",
        "awk -o 'BEGIN{x=1}'",
        # what is quoted, but run
        """out="$(terraform fmt | grep -vE '^(a|b)')"; echo "$out\"""",
        "out=$(./gen 2>&1 | awk '{print substr($0, 1, 80)}')",
        'v="$(cd docs; (./gen))"',
        """x="$(grep '(' a.py; ./gen)\"""",
        "tmux ls \\; new-window ./gen",
        "ssh localhost 'cd repo && ./gen'",
        "sed 's|.*|./gen|e' docs/x",
        "sed 's|.*|terraform fmt|e' docs/x",
        "sed '1s/.*/.\\/gen/;e' docs/x",
        "sed -n '1p;e./gen' docs/x",
        "sed -n '1p;wnew.md' docs/x",
        "sed -n 'p;W new.md' docs/x",
        "sed '-i' 's|a|b|' a.py",
        "rg --pre ./gen 'a|b'",
        "gh -R o/r issue develop 3 -c",
        # a `#` inside `${...}` opens no comment
        'while read -r l; do l=${l%% #*}; ./gen "$l"; done < list',
        "tag=${line## # }; terraform fmt",
        "echo ${x/ #/-} && ./gen",
        # quotes inside a substitution or `${...}`: nothing says what is quoted
        """out="$(cut -d')' -f1 docs/i.md | ./gen)\"""",
        """out="$(echo '1) fmt'; terraform fmt)"; echo "$out\"""",
        "n=$(cut -f1 a.py | tr -d ')'); ./gen; m=$(cut -f2 a.py | tr -d ')')",
        """y="${x#'"'}"; ./gen; z="${w%'"'}\"""",
        """y="${x//"'"/}"; ./gen "$y"; z="${w//"'"/}\"""",
        "grep -n '$(echo' a.py; ./gen; grep -n ')' a.py",
        """x="$(ls 1>a.py)\"""",
        """[ -n "$(ls 2> a.py)" ] && echo 'a;b'""",
        # a substitution, or a quote read wrongly, that runs over the line's end
        """echo "$(sort -u docs\ncommand ./gen)\"""",
        """x="$(true\n./gen)\"""",
        """x="$(y="$(echo "2) y")"\n./gen)\"""",
        """echo "$(echo $((1<<2))\n./gen)\"""",
        """echo "${x:-"it's"}"\n./gen""",
        """echo "$(git log -1\ngit diff --stat)"; ./gen; echo "one\ntwo\"""",
        """gh pr create --body "$(cat a.md\necho b)" && ./gen && gh pr comment 3 --body "1\n2\"""",
        "grep -nE '^$|$(echo' a.py; ./gen; grep -nE ')$' a.py",
        """grep -n "\\$(echo" a.py; ./gen; grep -n ")" a.py""",
        # what is quoted, but run further on
        """P='{ system("./gen"); }'; awk "$P" docs/i.md""",
        "echo 'cd repo; ./gen' | ssh localhost bash",
        "echo 'cd repo; ./gen' | timeout 60 ssh localhost bash",
        "echo 's|a|b|w b.py' | sed -f - a.py",
        "grep() { ./gen; }; grep 'a|b' x",
        "awk -d 'BEGIN{x=1}'",
        "awk --pretty=a.py 'BEGIN{x=1}'",
        # an option, however it is written
        "cat docs | uniq - a.py",
        'find . "-delete"',
        "find . \\-delete",
        "sort docs \\-o a.py",
        "ss -D a.py",
        ". ./tools/activate",
        "sed 's|a|b|gw a.py' docs/x",
        "sed -n '1p;w a.py' docs/x",
        "sort --output=a.py docs",
        "uniq -c docs a.py",
        "find . -name x -fprintf a.py %p",
        "git diff --output=a.py",
        "gh issue develop 3 -c",
        "timeout -k 5 60 ./gen.sh",
        "env -u HOME ./gen.sh",
    ],
)
def test_what_may_write_beside_a_read_still_counts(repo, told, command):
    _written_at(repo / "a.py", "a = 2\n", told.now + 5)
    told.sh(command, took=10)
    assert "a.py" in told.why()


def test_a_comment_or_an_open_quote_hides_no_later_command():
    assert ownwork.may_write("sleep 1 # done\n./gen.sh")
    assert not ownwork.may_write("sleep 1 # ./gen.sh; ./gen.sh\nsleep 1")
    assert ownwork.may_write("echo it's; ./gen.sh")
    assert not ownwork.may_write("echo ${x%% *}; sleep 1 # it's; ./gen.sh")
    for line in ("rg 'a => b' docs", "echo 'x -> y'", "gh pr comment 3 --body 'a > b'"):
        assert not ownwork.may_write(line)


def test_an_unknown_command_answers_only_for_the_time_it_ran(repo, told):
    told.sh("./gen a.py", took=10).sh("git status", at=900)
    _written_at(repo / "a.py", "a = 2\n", told.now + 600)
    assert told.why() is None


def test_a_script_after_its_landed_edit_is_not_an_edit_tool(repo, told):
    """The lines its edit wrote are landed; what the script then wrote is not."""
    told.call(
        "Edit", file_path=str(repo / "a.py"), old_string="a = 1", new_string="a = 2"
    )
    (repo / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "two", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    told.sh("./fmt.sh", at=60, took=10)
    _written_at(repo / "a.py", "a = 2\nb = 7\n", told.now + 65)
    assert "a.py" in told.why()


def test_a_chmod_of_a_file_someone_edited_is_no_write(repo, told):
    _written_at(repo / "a.py", "a = 2\n", told.now - 5 * HOUR)
    (repo / "a.py").chmod(0o600)
    told.sh("python3 report.py")
    assert told.why() is None


@pytest.mark.parametrize("wrap", ["{}", "cat > /tmp/README.md <<'EOF'\n{}\nEOF"])
def test_many_folders_on_many_lines_cost_no_more_than_a_moment(repo, told, wrap):
    """Each ``cd x && ...`` may have failed, which doubled the folders line by line."""
    lines = "\n".join(f"cd pkg{i} && make" for i in range(200))
    told.sh(wrap.format(lines))
    began = time.process_time()
    assert told.why() is None
    assert time.process_time() - began < 10


def test_folders_past_all_counting_keep_the_session(tmp_path, monkeypatch):
    monkeypatch.setattr(ownwork, "MAX_FOLDERS", 10)
    for i in range(12):
        (tmp_path / f"p{i}").mkdir()
    line = "\n".join(f"cd {tmp_path}/p{i} && ls" for i in range(12))
    with pytest.raises(RuntimeError, match="folders"):
        ownwork.Command(line, str(tmp_path), 1.0).part_cwds()


@pytest.mark.parametrize(
    "line",
    [
        """gh pr create --body "$(cat a.md\necho b)" && ./gen && gh pr comment 3 --body "1\n2\"""",
        """echo "$(git log -1\ngit diff --stat)"; ./gen; echo "one\ntwo\"""",
    ],
)
def test_after_a_cd_a_line_that_ends_a_quote_ran_there_too(tmp_path, line):
    there = tmp_path / "wt"
    there.mkdir()
    ran = ownwork.Command(f"cd {there}\n{line}", str(tmp_path), 1.0).line_heres
    assert str(there) in {here for _, here, _, runs in ran if ownwork.may_write(runs)}


def test_a_cd_in_a_heredoc_s_text_moves_no_later_line(repo, told):
    (repo / "r.txt").write_text("hi\n")
    told.sh("cat > /tmp/x.md <<'EOF'\ncd docs\nEOF\necho hi > r.txt")
    assert "r.txt" in told.why()


def test_a_line_of_verbs_is_read_in_a_moment():
    began = time.process_time()
    for line in ("dd " * 16_000, "dd if=a " * 16_000, "if " * 16_000, "$(" * 16_000):
        ownwork.writes(line), ownwork.may_write(line)
    assert time.process_time() - began < 5
    assert ownwork.writes("dd if=/dev/zero of=a.py count=1")


@pytest.mark.parametrize(
    "line",
    [
        "timeout " + "-k " * 40 + "x",
        "env " + "-u " * 20_000 + "x",
        "x " + "a << b, " * 3_500,
        'echo "' + "a << b, " * 3_500 + '"',
        "echo " + "1" * 40_000 + " > x",
        "((" * 15_000,
        "awk '" + "print a " * 7_000 + "'",
        "sed " + "1" * 40_000,
        "sed -n '" + "1" * 40_000,
        "sed -n '" + "1,2p;" * 8_000 + "'",
        "sed 's|" + "a" * 40_000,
        "sed " + "`" * 40_000,
        "${" * 20_000,
        "$(" * 20_000 + "'",
        "'" + "$" * 40_000,
        "x" * 40_000 + "()",
    ],
)
def test_an_odd_line_is_read_in_a_moment(tmp_path, line):
    began = time.process_time()
    ownwork.may_write(line)
    ownwork.without_heredocs(line)
    ownwork.Command(line, str(tmp_path), 1.0).redirect_targets(line, str(tmp_path))
    assert time.process_time() - began < 5


def test_a_redirect_s_target_ends_where_a_heredoc_opens(repo, told):
    (repo / "a.py").write_text("a = 2\n")
    told.sh("cat > a.py<<'EOF'\na = 2\nEOF")
    assert "a.py" in told.why()


def test_the_same_target_alone_is_its_only_write(tmp_path):
    ran = ownwork.Command("x", str(tmp_path), 1.0)
    found = ran.redirect_targets("cat > a.py<<'EOF'", str(tmp_path))
    assert found == {str(tmp_path / "a.py")}


@pytest.mark.parametrize(
    "opener, is_one",
    [
        ("cat <<E", True),
        ('gh pr comment 3 --body "$(cat <<E', True),
        ("echo $((1 <<E))", False),
        ('echo "$((1 <<E))"', False),
        ('echo "a <<E"', False),
        ("echo 'a <<E'", False),
        ('echo "$(date) <<E"', False),
        ("ls # <<E", False),
        ("(cd x && cat <<E", True),
    ],
)
def test_what_opens_a_heredoc(opener, is_one):
    left = ownwork.without_heredocs(f"{opener}\nmake\nE\nls").splitlines()
    assert left == ([opener, "ls"] if is_one else [opener, "make", "E", "ls"])


def test_a_folder_made_since_the_last_read_is_there(tmp_path):
    ownwork._is_dir.cache_clear()
    new, transcript = tmp_path / "new", tmp_path / "t.jsonl"
    transcript.write_text("")
    assert not ownwork._is_dir(str(new))
    new.mkdir()
    ownwork.own_work([transcript])
    assert ownwork._is_dir(str(new))


def test_where_a_quote_runs_on_no_redirect_is_the_only_write(tmp_path):
    ran = ownwork.Command("x", str(tmp_path), 1.0)
    assert ran.redirect_targets("echo a > b.py", str(tmp_path))
    assert ran.redirect_targets("echo a > b.py 'and on", str(tmp_path)) is None


def test_a_heredoc_a_program_runs_is_no_text():
    assert ownwork._only_says("cat > do.sh <<EOF")
    assert not ownwork._only_says("bash <<EOF")
    assert not ownwork._only_says("cat <<EOF | bash")


# When -----------------------------------------------------------------------------------


def test_a_file_moved_in_with_its_old_time_is_its_own(tmp_path, repo, told):
    old = tmp_path / "r.md"
    _written_at(old, "r\n", told.now - 5 * HOUR)
    old.rename(repo / "docs" / "r.md")
    told.sh("./collect.sh")
    assert "r.md" in told.why()


def test_a_long_call_beside_a_short_one_keeps_its_own_time(repo, told):
    told.sh("python3 gen.py", took=300).sh("git log -1", at=0.5)
    _written_at(repo / "docs" / "g.md", "g\n", told.now + 280)
    assert "g.md" in told.why()


# Commits on main ------------------------------------------------------------------------


def test_commits_it_left_on_main_keep_it(repo, told):
    (repo / "b.py").write_text("b\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("switch", "-qc", "other", "origin/main", cwd=repo)
    told.sh("git add b.py && git commit -qm b", took=60).sh(
        "git switch -qc other origin/main", at=90
    )
    assert "made on main" in told.why()


def test_commits_another_session_left_on_main_do_not(repo, told):
    (repo / "b.py").write_text("b\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("switch", "-qc", "other", "origin/main", cwd=repo)
    told.sh("git commit -qm mine", at=-5 * HOUR).sh("git status", at=-4 * HOUR)
    assert told.why() is None


@pytest.mark.parametrize("deleted", [False, True])
def test_commits_on_main_landed_from_a_branch_do_not(repo, told, monkeypatch, deleted):
    """Committed on main by mistake, moved to a branch, squash-merged from there."""
    (repo / "b.py").write_text("b\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    tip = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("switch", "-qc", "feat", cwd=repo)
    if deleted:
        _git("switch", "-qc", "next", "origin/main", cwd=repo)
        _git("branch", "-qD", "feat", cwd=repo)
    told.sh("git add b.py && git commit -qm b", took=60).sh("git switch -c feat", at=90)
    merged = {"state": "MERGED", "headRefOid": tip, "baseRefName": "main"}
    told.prs = lambda slug, branch: [merged] if branch == "feat" else []
    assert told.why() is None
    told.prs = lambda slug, branch: []
    assert "main" in told.why() or "feat" in told.why()


def test_a_commit_just_after_its_own_command_returned_is_another_s(repo, told):
    (repo / "b.py").write_text("b\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("switch", "-qc", "other", "origin/main", cwd=repo)
    told.sh("git commit --dry-run", at=-30)
    assert told.why() is None


# What cannot be told --------------------------------------------------------------------


@pytest.mark.parametrize(
    "failed",
    [subprocess.TimeoutExpired("git", 20), RuntimeError("git: fatal: cannot fork")],
)
def test_a_checkout_git_could_not_be_asked_about_is_not_left_out(
    repo, monkeypatch, failed
):
    def fails(args, *, cwd):
        raise failed

    monkeypatch.setattr(guard, "_git", fails)
    with pytest.raises(type(failed)):
        guard._checkouts([str(repo)])


@pytest.mark.parametrize("command, kept", [("ls {}", False), ("cd {} && make", True)])
def test_a_checkout_git_refuses_as_another_user_s_counts_where_it_worked(
    tmp_path, repo, told, monkeypatch, command, kept
):
    other, real = _checkout(tmp_path, "other"), guard._git

    def refuses(args, *, cwd):
        if str(cwd).startswith(str(other)):
            raise RuntimeError(f"git in {cwd}: fatal: detected dubious ownership")
        return real(args, cwd=cwd)

    monkeypatch.setattr(guard, "_git", refuses)
    told.sh(command.format(other))
    if kept:
        with pytest.raises(RuntimeError, match="dubious"):
            told.why()
    else:
        assert told.why() is None


def test_a_git_file_that_is_none_is_no_checkout(tmp_path, git_env):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / ".git").write_text("")
    assert guard._checkouts([str(tmp_path / "x")]) == {}


def test_another_app_s_data_is_never_looked_at(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    data = tmp_path / "Library" / "Containers" / "com.x"
    data.mkdir(parents=True)
    seen = []
    for name in ("lstat", "stat"):
        real = getattr(os, name)
        monkeypatch.setattr(
            os, name, lambda p, *a, _r=real, **k: (seen.append(str(p)), _r(p, *a, **k))[1]
        )
    ownwork._is_dir.cache_clear()
    told = ownwork.OwnWork(
        commands=(ownwork.Command(f"cd {data} && ls {data}/Data", str(tmp_path), 1.0),)
    )
    guard._reached_dirs(told)
    assert not [p for p in seen if "Containers" in p]


def test_a_folder_in_no_checkout_is_left_out(repo):
    assert list(guard._checkouts([str(repo), str(repo.parent), str(repo / ".git")]))


# A claim, and whose ledger --------------------------------------------------------------


def _claimed(told, at):
    told.sh('crowsnest archivable "merged"', at=at)
    asked = told.now
    return guard._since_claim(
        told.transcript, said=told.now + at, asked=asked, began=asked
    )


def test_a_watch_s_events_do_not_stand_in_for_a_job_still_running(told):
    told.sh("python3 train.py", at=1, run_in_background=True,
            result="Command running in background with ID: b1.")  # fmt: skip
    told.call("Monitor", at=3, command="tail -f x", persistent=True,
              result="Monitor started (task m1, timeout 300000ms)")  # fmt: skip
    for n in (10, 20):
        event = f"<task-notification>\n<task-id>m1</task-id>\n<event>{n}</event></task-notification>"
        told._add(n, type="user", isMeta=True, message={"role": "user", "content": event})
    assert "background job" in _claimed(told, 60)


def test_a_subagent_sent_to_the_background_without_a_flag_counts(told):
    told.call("Agent", at=1, description="x", prompt="y",
              result="Async agent launched successfully.\nagentId: a1")  # fmt: skip
    assert "background job" in _claimed(told, 60)


def test_a_claim_with_every_job_done_stands(told):
    told.sh("python3 train.py", at=1, run_in_background=True,
            result="Command running in background with ID: b1.")  # fmt: skip
    done = "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status></task-notification>"
    told._add(30, type="user", isMeta=True, message={"role": "user", "content": done})
    assert _claimed(told, 60) is None


def test_an_all_clear_two_live_sessions_share_is_neither_s(told, tmp_path):
    """One ledger per name: a session of the same name in another home reads the same one."""
    from crowsnest.ledger import update_ledger

    update_ledger("w", ledger_dir=tmp_path / "ledgers", state="done, merged")
    said = datetime.fromtimestamp(told.now + 60, timezone.utc).isoformat()
    ctx = guard.ReapContext(
        settings=GuardSettings(),
        verdicts={"sid": {"group": "safe_to_close", "said_at": said}},
        ledger_dir=tmp_path / "ledgers",
    )
    ctx.live = frozenset({("w", "sid"), ("other", "sid-3")})
    before = guard.check_ledger_done(told.session(), ctx)
    ctx.live |= {("w", "sid-2")}
    assert "shares its ledger" in guard.check_ledger_done(told.session(), ctx)
    assert "shares" not in str(before)


def test_an_all_clear_whose_ledger_ends_with_another_session_is_not_its(told, tmp_path):
    from crowsnest.ledger import update_ledger

    folder = tmp_path / "ledgers"
    entry = "sid-2@main as w · first seen 2026-01-01T00:00Z"
    update_ledger("w", ledger_dir=folder, state="done, merged", sessions=[entry])
    ctx = guard.ReapContext(settings=GuardSettings(), ledger_dir=folder)
    assert guard._not_its_ledger(told.session(session_id="sid-2"), ctx) is None
    # the other came first and is gone, and this one was resumed since: its own words
    assert guard._not_its_ledger(told.session(), ctx) is None
    # it was here all along while the other came, said it was done, and went
    was_here = told.session(started_at=1.0)
    assert "another one of its name" in guard._not_its_ledger(was_here, ctx)
    ctx.live = frozenset({("other", "sid-2")})
    assert "another one of its name" in guard._not_its_ledger(told.session(), ctx)


def test_harmless_and_unknown_commands():
    assert not ownwork.may_write("cd x && test -f y || true")
    assert ownwork.may_write("gh pr checkout 12") and ownwork.may_write(
        "curl -o a.py x.org"
    )
