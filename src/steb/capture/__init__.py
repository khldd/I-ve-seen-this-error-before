"""Error capture: run a command and record its failure with context.

* :mod:`~steb.capture.runner` runs a command through ``subprocess`` (no shell), streams its
  stderr live and keeps a capped copy.
* :mod:`~steb.capture.context` collects the context: command, cwd, project, git branch / commit,
  OS, language and the versions of the packages in the stack trace.
* :mod:`~steb.capture.service` ties it together for ``steb run`` / ``steb fix`` and the MCP
  tools, including the hint to link a fix when a previously failing command succeeds.
"""
