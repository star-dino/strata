# Strata

- Use uv for Python. Run `bash tests/run_tests.sh core` and relevant tests after changes.
- Keep project data, credentials and run evidence outside this repository.
- Keep each experiment attempt and blind review in its own private, resumable session. Retain its thread ID and resume only an explicitly selected thread.
- Export only allowlisted files. Preserve raw CLI event streams locally and keep blind reviews isolated.
- Keep controlled experiments single-variable. Freeze the base, landmarks, references, model, effort, and original brief and delivery bytes except for the declared variable.
- Keep runtime instructions concise and in English. Write project documentation in Chinese.
