# kelnishi/homebrew-tap

Homebrew formulae for [a-mail](https://github.com/kelnishi/a-mail).

```bash
brew install kelnishi/tap/a-mail
amail setup
```

`amail update` upgrades it later (`brew upgrade a-mail`, then setup with the same choices).

The formula follows a-mail's PyPI package, `a-mail-agents`. `.github/workflows/update-a-mail.yml` checks PyPI once a day, and on a manual
run, from a Linux runner. When a new version is out, a macOS runner installs, tests and audits it
before committing it, so macOS runs once per release. A manual run right after a release can name it
(`version` input); the run then waits for PyPI to serve that release rather than reading a cached
answer from before it. The source of these files is
`packaging/homebrew-tap/` in the a-mail repository.
