# kelnishi/homebrew-tap

Homebrew formulae for [a-mail](https://github.com/kelnishi/a-mail).

```bash
brew install kelnishi/tap/a-mail
amail setup
```

`amail update` upgrades it later (`brew upgrade a-mail`, then setup with the same choices).

The formula follows a-mail's PyPI package, `a-mail-agents`. `.github/workflows/update-a-mail.yml` checks PyPI once a day, and on a manual
run, then installs, tests and audits the new version before committing it. The source of these files is
`packaging/homebrew-tap/` in the a-mail repository.
