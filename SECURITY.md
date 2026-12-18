# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :---: |
| `0.1.x` | Yes |

## Security Architecture

- **Zero External Runtime Dependencies**: `ddlcanvas` relies solely on the Python standard library on Python 3.11+ (`tomli` backport on Python 3.10), eliminating transitive supply-chain risk.
- **Read-Only SQLite Introspection**: When inspecting `.db` or `.sqlite` files, `ddlcanvas` connects with `PRAGMA query_only = ON`, reads schema catalog `PRAGMA` metadata only, and closes connections deterministically.
- **Localhost-Only Studio Binding**: `ddlcanvas studio` binds strictly to `127.0.0.1` by default and enforces request body size limits on `/api/analyze`.
- **Safe SVG & HTML Escaping**: All SQL table names, column names, types, and constraint expressions are XML/HTML-escaped prior to SVG and HTML rendering to prevent XSS via untrusted DDL files.

## Reporting a Vulnerability

Please report suspected security vulnerabilities privately via [GitHub Security Advisories](https://github.com/chuanfeng-he/ddlcanvas/security/advisories/new). Do not open public issues for undisclosed vulnerabilities.
