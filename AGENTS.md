# Agent Instructions

## Copyright and SPDX headers

`LICENSE` and `NOTICE` are the canonical legal notices for the project. Per-file SPDX headers provide machine-readable attribution but do not replace those files.

Use this header when creating a new source file, adapting the comment syntax to the file type:

```python
# SPDX-License-Identifier: BSD-3-Clause
# SPDX-FileCopyrightText: <year> Andrew Senetar and Send2Trash contributors
```

When making a substantive change to an existing source file that has a legacy copyright header, migrate that header to SPDX form. Preserve every existing copyright holder and year exactly; do not drop or rewrite prior attribution. For example:

```python
# SPDX-License-Identifier: BSD-3-Clause
# SPDX-FileCopyrightText: 2017 Virgil Dupras
# SPDX-FileCopyrightText: 2017-2026 Andrew Senetar and Send2Trash contributors
```

Rules for updating headers:

- Do not bulk-migrate files only to change headers; migrate a file's header when otherwise making a substantive change to that file.
- Add or update a copyright line only for substantive copyrightable changes, not for purely mechanical formatting, linting, or generated changes.
- Use the project-level attribution `Andrew Senetar and Send2Trash contributors` where appropriate; use a more specific contributor notice instead when accuracy requires it.
- Never remove existing copyright holders or years. If unsure whether a conversion is accurate, leave the existing copyright lines in place and add accurate SPDX lines around them.
- Do not change the BSD-3-Clause license terms, `LICENSE`, or `NOTICE` as part of routine source-file updates.
