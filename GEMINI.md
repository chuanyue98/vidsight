# Vidsight Project Instructions

## Workflows

### Code Review
- **Mandatory Review**: After implementing any new feature, code change, or bug fix, the agent MUST invoke a subagent (e.g., `codebase_investigator` or `generalist`) to perform a detailed review.
- **Review Scope**: The review should cover code quality, edge cases, test coverage, and alignment with project conventions.
- **Addressing Feedback**: When review comments are received (e.g., from `gemini-code-assist` in a PR), the agent MUST:
    1. Systematically address each point.
    2. **Resolve** the corresponding threads on GitHub once fixed.
    3. If a suggestion is not implemented, provide a clear technical rationale as a reply.
- **Actionable Feedback**: Address all critical issues identified by the subagent before finalizing the task or merging PRs.

## Engineering Standards
- **Testing**: Use `pytest` for all tests. Integration tests must use isolated databases.
- **Environment**: Use `uv` for dependency management and Python 3.12 for execution.
- **CI**: GitHub Actions workflow (`tests.yml`) must remain passing.
