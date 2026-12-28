# crowsnest.dependsguard

Land in order across repositories: refuse a merge whose declared dependencies are not in (#309).

A change in one repository can need a change in another, and git cannot see it. The
change says so in its description, `Depends-On: owner/lib#12` (Zuul’s word), and
mergeset reads the declaration and the state of each change it names
(`mergeset.depends.check_change()`): landed on the default branch, and released
where the repository makes releases, since a consumer that installs from a registry
sees nothing before that. A dependency in the PR’s own repository needs only to land
(addaix/crowsnest#603): the PR is built on that default branch, not on a release. This module is the mode around it: *when* to ask (just before
a merge), and what to do with a change that must not land yet (refuse, and say what it
waits on).

When
: `PreToolUse` hooks ([`crowsnest.init.HOOKS`](crowsnest.init.html.md#crowsnest.init.HOOKS)), all answered by [`handle()`](#crowsnest.dependsguard.handle):
  `Bash` filtered by Claude Code’s `if` to `gh pr merge` (`pre-merge`) and to
  `gh api ... /pulls/N/merge` (`pre-merge-api`), and the GitHub connector’s
  `merge_pull_request` tool (`pre-merge-tool`). A merge the session’s own tool
  call does not show is not seen: one run inside a script or another command (a
  landing tool that calls `gh` itself must ask mergeset on its own), a `git push`
  to the default branch, a merge in the forge’s web page.

What it says
: Nothing, when the PR declares no dependency or every one is ready. Otherwise a
  `deny` whose reason is mergeset’s report: each dependency waiting (open, merged
  into another branch, or landed and not yet released), blocked (closed without
  landing) or unknown, or a declaration that cannot be read; and how to wait.

The switch
: `[depends_on] enabled` in the config file, on by default: the declaration is the
  opt-in, and a PR without a `Depends-On` line costs one GraphQL call.

A hook runs inside somebody else’s turn, so [`handle()`](#crowsnest.dependsguard.handle) never raises. It fails open
on what it cannot read about the merge itself (which PR it is, or the PR’s own
description): the merge goes ahead and `hook.log` says why. It never fails open on a
declaration: a line it cannot read, a dependency it cannot read, and a check that does
not finish within [`DEADLINE`](#crowsnest.dependsguard.DEADLINE) seconds all refuse. `mergeset` is the
`integrate` extra; without it (or with one too old to have `mergeset.depends`)
the mode is silent.

### Module Attributes

| [`PRE_MERGE`](#crowsnest.dependsguard.PRE_MERGE)    | The hook kinds this module answers (`crowsnest hook <kind>`).                                                                                                   |
|---------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`MCP_MERGE`](#crowsnest.dependsguard.MCP_MERGE)    | The GitHub connector's merge tool, as Claude Code names an MCP tool.                                                                                            |
| [`DEADLINE`](#crowsnest.dependsguard.DEADLINE)     | under the hooks' own timeout (60 s), past which Claude Code would let the merge go unchecked.                                                                   |
| [`abandoned`](#crowsnest.dependsguard.abandoned)    | True once a check was abandoned at its deadline with `gh` calls still running in worker threads; the CLI then exits without waiting for them.                   |
| [`UNRESOLVABLE`](#crowsnest.dependsguard.UNRESOLVABLE) | A target that only the shell knows (a variable, a substitution, piped arguments).                                                                               |
| [`Checker`](#crowsnest.dependsguard.Checker)      | Where a PR's description and a dependency's state come from: `(repo_spec, number) -> mergeset.depends.DependsReport`; raises when the PR itself cannot be read. |

### Functions

| [`handle`](#crowsnest.dependsguard.handle)(kind, payload, \*[, config, checker, ...])   | Answer one `PreToolUse` hook: `{"deny": reason}`, `{"ok": [...]}`, or `{"skipped": why}`.   |
|------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------|
| [`hook_output`](#crowsnest.dependsguard.hook_output)(result)                                 | The JSON a `PreToolUse` hook prints for `result`, or `None` to print nothing.               |
| [`lander_reason`](#crowsnest.dependsguard.lander_reason)(prs)                                  | The text a merge refused for the lander shows the session.                                  |
| [`merge_targets`](#crowsnest.dependsguard.merge_targets)(command)                              | Every merge in `command`: `{"pr": number | url | branch | "" | "?", "repo": spec | ""}`.    |
| [`reason_for`](#crowsnest.dependsguard.reason_for)(reports)                                 | The text a refused merge shows the session: mergeset's lines, then what to do.              |
| [`resolve_target`](#crowsnest.dependsguard.resolve_target)(target, directories, \*[, ...])      | `(owner/name, number)` of the PR a merge names, or `None`.                                  |

### crowsnest.dependsguard.Checker

Where a PR’s description and a dependency’s state come from:
`(repo_spec, number) -> mergeset.depends.DependsReport`; raises when the PR itself
cannot be read.

alias of [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)], [`object`](https://docs.python.org/3/builtins/functions.html#object)]

### crowsnest.dependsguard.DEADLINE *= 45.0*

under the hooks’ own timeout (60 s), past which
Claude Code would let the merge go unchecked.

* **Type:**
  Seconds the whole check may take

### crowsnest.dependsguard.MCP_MERGE *= re.compile('^mcp_\_.\*github.\*_\_merge_pull_request$')*

The GitHub connector’s merge tool, as Claude Code names an MCP tool.

### crowsnest.dependsguard.PRE_MERGE *= 'pre-merge'*

The hook kinds this module answers (`crowsnest hook <kind>`). Three commands, not
one, because `crowsnest init` registers a command once per event.

### crowsnest.dependsguard.UNRESOLVABLE *= '?'*

A target that only the shell knows (a variable, a substitution, piped arguments).

### crowsnest.dependsguard.abandoned *= False*

True once a check was abandoned at its deadline with `gh` calls still running in
worker threads; the CLI then exits without waiting for them.

### crowsnest.dependsguard.handle(kind, payload, \*, config=None, checker=<function \_mergeset_checker>, find_pr=<function open_pr_of>, deadline=45.0, lander_on=None)

Answer one `PreToolUse` hook: `{"deny": reason}`, `{"ok": [...]}`, or `{"skipped": why}`.

A merge in a repository that lands through its standing lander (#304; `lander_on`,
default the repository’s `CROWSNEST_LANDER` variable, read once per merge) is
refused first, whatever `[depends_on]` says: the session hands it off instead.

Never raises: a failure is a line in `hook.log` and `{"skipped": ...}`, and the
merge goes ahead.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### crowsnest.dependsguard.hook_output(result)

The JSON a `PreToolUse` hook prints for `result`, or `None` to print nothing.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### crowsnest.dependsguard.lander_reason(prs)

The text a merge refused for the lander shows the session.

```pycon
>>> print(lander_reason([('o/app', 12)]))
Refused by crowsnest: o/app lands through its standing lander, so sessions do not merge there. Hand it off instead: `crowsnest land 12 --repo o/app`. The lander validates it with the other ready changes and replies on the PR and in this session: Landed, or Sent back with the reason. If the lander itself is stuck, `crowsnest lander off o/app` turns it off for every session.
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.dependsguard.merge_targets(command)

Every merge in `command`: `{"pr": number | url | branch | "" | "?", "repo": spec | ""}`.

`"?"` is a PR only the shell knows (`$n`, `$(...)`, `xargs`).

```pycon
>>> merge_targets('gh pr merge 12 --squash -R o/r')
[{'pr': '12', 'repo': 'o/r'}]
>>> merge_targets('cd app && gh pr merge --squash --delete-branch')
[{'pr': '', 'repo': ''}]
>>> merge_targets('gh pr checks 3 && gh pr merge https://github.com/o/r/pull/3 --squash')
[{'pr': 'https://github.com/o/r/pull/3', 'repo': ''}]
>>> merge_targets('GH_REPO=o/x gh pr merge 5')
[{'pr': '5', 'repo': 'o/x'}]
>>> merge_targets('gh api -X PUT repos/o/r/pulls/7/merge')
[{'pr': '7', 'repo': 'o/r'}]
>>> merge_targets('echo 5 | xargs gh pr merge')
[{'pr': '?', 'repo': ''}]
>>> merge_targets('gh pr view 3')
[]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]

### crowsnest.dependsguard.reason_for(reports)

The text a refused merge shows the session: mergeset’s lines, then what to do.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.dependsguard.resolve_target(target, directories, \*, find_pr=<function open_pr_of>, environ=environ({'SHELL': '/bin/bash', 'SELENIUM_JAR_PATH': '/usr/share/java/selenium-server.jar', 'GITHUB_WORKSPACE': '/home/runner/work/crowsnest/crowsnest', 'JAVA_HOME_11_X64': '/usr/lib/jvm/temurin-11-jdk-amd64', 'JAVA_HOME_25_X64': '/usr/lib/jvm/temurin-25-jdk-amd64', 'PROJECT_NAME': 'crowsnest', 'PKG_CONFIG_PATH': '/opt/hostedtoolcache/Python/3.12.16/x64/lib/pkgconfig', 'GITHUB_PATH': '/home/runner/work/_temp/_runner_file_commands/add_path_46d7efe2-ec1b-41e4-86a1-0651d06649e3', 'GITHUB_ACTION': '_\_i2mint_epythet', 'JAVA_HOME': '/usr/lib/jvm/temurin-25-jdk-amd64', 'GITHUB_RUN_NUMBER': '2721', 'RUNNER_NAME': 'GitHub Actions 1000045647', 'GRADLE_HOME': '/usr/share/gradle-9.9.4', 'GITHUB_REPOSITORY_OWNER_ID': '159425785', 'ACTIONS_RUNNER_ACTION_ARCHIVE_CACHE': '/opt/actionarchivecache', 'XDG_CONFIG_HOME': '/home/runner/.config', 'Python_ROOT_DIR': '/opt/hostedtoolcache/Python/3.12.16/x64', 'MEMORY_PRESSURE_WRITE': 'c29tZSAyMDAwMDAgMjAwMDAwMAA=', 'DOTNET_SKIP_FIRST_TIME_EXPERIENCE': '1', 'ANT_HOME': '/usr/share/ant', 'GITHUB_TRIGGERING_ACTOR': 'thorwhalen', 'pythonLocation': '/opt/hostedtoolcache/Python/3.12.16/x64', 'GITHUB_REF_TYPE': 'branch', 'HOMEBREW_CLEANUP_PERIODIC_FULL_DAYS': '3650', 'ACTIONS_RUNNER_RETURN_JOB_RESULT_FOR_HOSTED': '1', 'ANDROID_NDK': '/usr/local/lib/android/sdk/ndk/27.3.13750724', 'BOOTSTRAP_HASKELL_NONINTERACTIVE': '1', 'PWD': '/home/runner/work/crowsnest/crowsnest', 'PIPX_BIN_DIR': '/opt/pipx_bin', 'LOGNAME': 'runner', 'GITHUB_ARTIFACTS_LIST': '/home/runner/work/_temp/_runner_file_commands/artifacts_list_46d7efe2-ec1b-41e4-86a1-0651d06649e3', 'GITHUB_REPOSITORY_ID': '1359083935', 'GITHUB_ACTIONS': 'true', 'USE_BAZEL_FALLBACK_VERSION': 'silent:', 'ANDROID_NDK_LATEST_HOME': '/usr/local/lib/android/sdk/ndk/30.0.16248370', 'SYSTEMD_EXEC_PID': '2053', 'GITHUB_SHA': '5704cbdb3480668bb149b101a1b723480746f6fb', 'GITHUB_WORKFLOW_REF': 'addaix/crowsnest/.github/workflows/ci.yml@refs/heads/main', 'POWERSHELL_DISTRIBUTION_CHANNEL': 'GitHub-Actions-Linux', 'RUNNER_ENVIRONMENT': 'github-hosted', 'DOTNET_MULTILEVEL_LOOKUP': '0', 'GOROOT_1_27_X64': '/opt/hostedtoolcache/go/1.27.5/x64', 'GITHUB_REF': 'refs/heads/main', 'RUNNER_OS': 'Linux', 'GITHUB_REF_PROTECTED': 'false', 'HOME': '/home/runner', 'GITHUB_API_URL': 'https://api.github.com', 'LANG': 'C.UTF-8', 'GOROOT_1_25_X64': '/opt/hostedtoolcache/go/1.25.14/x64', 'RUNNER_TRACKING_ID': 'github_ca97f070-a6a4-430e-9fcf-1ffb7ff04d47', 'RUNNER_ARCH': 'X64', 'MEMORY_PRESSURE_WATCH': '/sys/fs/cgroup/system.slice/hosted-compute-agent.service/memory.pressure', 'RUNNER_TEMP': '/home/runner/work/_temp', 'GITHUB_STATE': '/home/runner/work/_temp/_runner_file_commands/save_state_46d7efe2-ec1b-41e4-86a1-0651d06649e3', 'EDGEWEBDRIVER': '/usr/local/share/edge_driver', 'JAVA_HOME_21_X64': '/usr/lib/jvm/temurin-21-jdk-amd64', 'GITHUB_ENV': '/home/runner/work/_temp/_runner_file_commands/set_env_46d7efe2-ec1b-41e4-86a1-0651d06649e3', 'GITHUB_EVENT_PATH': '/home/runner/work/_temp/_github_workflow/event.json', 'INVOCATION_ID': '94c24bbc13a641eb993f7474cdf32ca0', 'GITHUB_EVENT_NAME': 'push', 'GITHUB_RUN_ID': '52374975260', 'JAVA_HOME_17_X64': '/usr/lib/jvm/temurin-17-jdk-amd64', 'ANDROID_NDK_HOME': '/usr/local/lib/android/sdk/ndk/27.3.13750724', 'GITHUB_STEP_SUMMARY': '/home/runner/work/_temp/_runner_file_commands/step_summary_46d7efe2-ec1b-41e4-86a1-0651d06649e3', 'HOMEBREW_NO_AUTO_UPDATE': '1', 'GITHUB_ACTOR': 'thorwhalen', 'NVM_DIR': '/home/runner/.nvm', 'SGX_AESM_ADDR': '1', 'GITHUB_RUN_ATTEMPT': '1', 'ANDROID_HOME': '/usr/local/lib/android/sdk', 'GITHUB_GRAPHQL_URL': 'https://api.github.com/graphql', 'ACCEPT_EULA': 'Y', 'USER': 'runner', 'PSModulePath': '/root/.local/share/powershell/Modules:/usr/local/share/powershell/Modules:/opt/microsoft/powershell/7/Modules:/usr/share/az_15.6.1', 'GITHUB_ACTION_PATH': '/home/runner/work/_actions/i2mint/epythet/master/actions/publish-github-pages', 'GITHUB_SERVER_URL': 'https://github.com', 'PIPX_HOME': '/opt/pipx', 'GECKOWEBDRIVER': '/usr/local/share/gecko_driver', 'CHROMEWEBDRIVER': '/usr/local/share/chromedriver-linux64', 'SHLVL': '1', 'ANDROID_SDK_ROOT': '/usr/local/lib/android/sdk', 'VCPKG_INSTALLATION_ROOT': '/usr/local/share/vcpkg', 'GITHUB_ACTOR_ID': '1906276', 'ACTIONS_ORCHESTRATION_ID': '47a84f1e-08e6-8275-825a-c155a45cc02a.ci.github-pages._\_default', 'RUNNER_TOOL_CACHE': '/opt/hostedtoolcache', 'ImageVersion': '20261214.36.1', 'Python3_ROOT_DIR': '/opt/hostedtoolcache/Python/3.12.16/x64', 'DOTNET_NOLOGO': '1', 'GITHUB_ARTIFACTS': '/home/runner/work/_temp/_runner_file_commands/artifacts_46d7efe2-ec1b-41e4-86a1-0651d06649e3', 'GITHUB_WORKFLOW_SHA': '5704cbdb3480668bb149b101a1b723480746f6fb', 'GITHUB_REF_NAME': 'main', 'GITHUB_JOB': 'github-pages', 'LD_LIBRARY_PATH': '/opt/hostedtoolcache/Python/3.12.16/x64/lib:/opt/hostedtoolcache/Python/3.11.18/x64/lib', 'XDG_RUNTIME_DIR': '/run/user/1001', 'AZURE_EXTENSION_DIR': '/opt/az/azcliextensions', 'GOROOT_1_26_X64': '/opt/hostedtoolcache/go/1.26.12/x64', 'GITHUB_REPOSITORY': 'addaix/crowsnest', 'Python2_ROOT_DIR': '/opt/hostedtoolcache/Python/3.12.16/x64', 'ANDROID_NDK_ROOT': '/usr/local/lib/android/sdk/ndk/27.3.13750724', 'CHROME_BIN': '/usr/bin/google-chrome', 'GITHUB_RETENTION_DAYS': '90', 'JOURNAL_STREAM': '10:14050', 'RUNNER_WORKSPACE': '/home/runner/work/crowsnest', 'GITHUB_ACTION_REPOSITORY': '', 'HCA_CLOUD_PROVIDER': 'azure', 'PATH': '/opt/hostedtoolcache/Python/3.12.16/x64/bin:/opt/hostedtoolcache/Python/3.12.16/x64:/opt/hostedtoolcache/Python/3.11.18/x64/bin:/opt/hostedtoolcache/Python/3.11.18/x64:/snap/bin:/home/runner/.local/bin:/opt/pipx_bin:/home/runner/.cargo/bin:/home/runner/.config/composer/vendor/bin:/usr/local/.ghcup/bin:/home/runner/.dotnet/tools:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/games:/usr/local/games:/snap/bin', 'GITHUB_BASE_REF': '', 'GHCUP_INSTALL_BASE_PREFIX': '/usr/local', 'CI': 'true', 'SWIFT_PATH': '/usr/share/swift/usr/bin', 'ImageOS': 'ubuntu26', 'GITHUB_REPOSITORY_OWNER': 'addaix', 'GITHUB_HEAD_REF': '', 'GITHUB_ACTION_REF': '', 'ENABLE_RUNNER_TRACING': 'true', 'GITHUB_WORKFLOW': 'Continuous Integration', 'DEBIAN_FRONTEND': 'noninteractive', 'GITHUB_OUTPUT': '/home/runner/work/_temp/_runner_file_commands/set_output_46d7efe2-ec1b-41e4-86a1-0651d06649e3', 'AGENT_TOOLSDIRECTORY': '/opt/hostedtoolcache', '_': '/opt/hostedtoolcache/Python/3.12.16/x64/bin/epythet', 'EPYTHET_PROJECT_DIR': '/home/runner/work/crowsnest/crowsnest', 'EPYTHET_OVERRIDES': '{"api_generator": "autosummary", "ignore": ["tests/", "scrap/", "examples/"]}', 'EPYTHET_BUILD_INFO': '{"schema_version": 1, "built_at": "2026-12-28T20:12:40Z", "package": {"name": "crowsnest", "version": "0.0.516", "display_name": "crowsnest", "source": "pyproject.toml"}, "git": {"available": true, "commit": "5704cbdb3480668bb149b101a1b723480746f6fb", "short_commit": "5704cbd", "branch": "main", "tags": [], "dirty": false, "remote_url": "https://github.com/addaix/crowsnest", "commit_url": "https://github.com/addaix/crowsnest/commit/5704cbdb3480668bb149b101a1b723480746f6fb", "error": null}, "ci": {"provider": "github", "repository": "addaix/crowsnest", "sha": "5704cbdb3480668bb149b101a1b723480746f6fb", "sha_in_history": true, "ref": "refs/heads/main", "ref_name": "main", "run_id": "52374975260", "run_url": "https://github.com/addaix/crowsnest/actions/runs/52374975260", "server_url": "https://github.com"}, "tools": {"epythet": "0.2.36", "sphinx": "9.1.1", "docutils": "0.22.4", "python": "3.12.16"}, "config": {"theme": "auto", "html_theme": "shibuya", "accent": "#91390a", "mode": "auto", "api_generator": "autosummary", "ignore": ["tests/", "scrap/", "examples/"], "agent_outputs": true, "aggregates": ["md"], "ai_artifacts": true, "provenance": true, "docs_dir": "docsrc"}, "site": {"modules_documented": null, "objects_documented": null}, "pypi": {"checked": true, "latest": "0.0.517", "relation": "behind", "error": null}, "reproduce": "git clone https://github.com/addaix/crowsnest && cd crowsnest\\\\ngit checkout 5704cbdb3480668bb149b101a1b723480746f6fb\\\\npip install \\\\"epythet==0.2.36\\\\"\\\\nepythet quickstart . --ignore tests/ scrap/ examples/", "warnings": [], "alignment": {"aligned": false, "notes": ["The documented version (0.0.516) is behind the latest release on PyPI (0.0.517): \`pip install crowsnest\` gives newer code than these docs describe."]}}', 'DOCUTILSCONFIG': '/home/runner/work/crowsnest/crowsnest/docsrc/docutils.conf', 'SPHINX_LLM_SUMMARY_EXTRA_BODY': '{"reasoning_effort": "none"}'}))

`(owner/name, number)` of the PR a merge names, or `None`.

As `gh` reads it: a url names both; otherwise the repository is `--repo`, else
`$GH_REPO`, else the checkout the command runs in; no argument, or a branch name,
is that branch’s open PR.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)
