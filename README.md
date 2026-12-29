# System Capability Report

A small, dependency-free Python CLI for obtaining a deliberately minimal, read-only capacity snapshot before deciding whether a computer might be suitable for a local workload. It prints JSON only. Unlike general inventory tools, it intentionally omits personally identifying system data.

## Running

Requires Python 3.9 or later; no packages to install.

```bash
python3 capability.py
python3 capability.py --disk /tmp
```

On Windows, use `py -3 capability.py`; for the optional disk report, provide a known local path. Without `--disk`, no disk-capacity query is made. The path is never echoed into the result. Use only a known local filesystem: an OS-mounted remote filesystem can cause network traffic at the operating-system level even though the CLI itself does not open network connections. UNC-style and URL-style paths are refused. Run from a trusted copy of the code; no system settings are changed and no elevated privileges are required.

## Output

- `schema_version`: 1.
- `system_family`: Linux, Windows, macOS or other (lowercase).
- `cpu`: normalized architecture, reported logical core count, and Python process bitness. The core count is what the platform reports, not a guaranteed CPU quota or number of physical cores.
- `memory`: total bytes, available bytes, source and status. Linux uses kernel MemTotal/MemAvailable, Windows uses GlobalMemoryStatusEx, macOS reports total only because a conservative equivalent availability measure is not used. Unknown values are JSON null. Values may reflect a host rather than container resource limits and will change over time.
- Optional `disk`: total and free bytes for the filesystem containing the selected local path, with status. This does not test disk speed, health, root privileges or free space on other volumes.

The report does not contain hostnames, user names, serial numbers, IP addresses, credentials, environment variables, installed application lists, or filenames. It does not perform targeted discovery of those identifiers. It does not initiate network requests, modify files, or recommend an LLM based on RAM alone. This is a capability snapshot, not hardware compatibility or security certification.

Exit codes: 0 for a report (unknown memory fields are represented as null); 2 if the optional disk query is rejected/unavailable or CLI argument parsing fails.

## Tests

```bash
python3 -B -m unittest -v
```

Tests cover the Linux parser, synthetic API responses for Windows and macOS, schema and privacy expectations, and actual CLI subprocesses. Native Windows/macOS verification remains pending. Tested on Linux only.

License: MIT.

## Development and maintenance

This project was created with AI-assisted development and testing under the direction of Dimos Galatakis. Report reproducible issues with synthetic examples, not private system reports or personal file inventories.
