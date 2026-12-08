# Limit agent memory on Linux

On Linux with systemd and cgroup v2, you can give each Claude Code or Codex
session its own memory limit. Copy [the example launcher](../scripts/agent-memory-limit.example.sh)
outside the checkout and adjust `MemoryMax` and `MemorySwapMax` for your machine.

```sh
install -Dm755 scripts/agent-memory-limit.example.sh "$HOME/.local/bin/twicc-agent-scope"
export TWICC_AGENT_LAUNCHER="$HOME/.local/bin/twicc-agent-scope"
```

Set the variable in the environment that starts the TwiCC backend, or in TwiCC's
`.env`. Restart TwiCC to apply the setting to new agent processes. Each process
starts in a separate systemd scope. An OOM inside that scope stops the agent and
its child processes. TwiCC, the tmux server, and other sessions are outside it.

A custom launcher receives the provider executable in `TWICC_AGENT_REAL_BINARY`
and its original arguments in `"$@"`. It must preserve the working directory
and standard streams. Use `exec` so TwiCC can track the agent PID. Leave
`TWICC_AGENT_LAUNCHER` unset to use direct launches.
