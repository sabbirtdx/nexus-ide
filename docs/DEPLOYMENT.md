# Publish the NEXUS IDE showcase

The repository includes a static, responsive showcase website and a GitHub Actions deployment workflow.

## One-time GitHub Pages setup

The first deployment check reached the **Configure GitHub Pages** step and GitHub returned `404 Not Found`. This means a Pages site has not yet been enabled/configured for this repository.

A repository owner must perform this one-time setting:

1. Open [NEXUS IDE repository settings](https://github.com/sabbirtdx/nexus-ide/settings/pages).
2. Find **Build and deployment**.
3. Set **Source** to **GitHub Actions**.
4. Save if GitHub presents a save control.

This is a repository-level setting. The connected GitHub workflow cannot enable it automatically with the default `GITHUB_TOKEN`; GitHub's configure-pages action requires a separately authorized token for automatic enablement.

## Run the deployment

After Pages is enabled:

1. Open [GitHub Actions](https://github.com/sabbirtdx/nexus-ide/actions/workflows/deploy-pages.yml).
2. Select **Deploy NEXUS IDE showcase to GitHub Pages**.
3. Choose **Run workflow** on the `main` branch.

The workflow validates the website files, stages the public site, uploads the Pages artifact, and deploys it.

## Expected public URL

`https://sabbirtdx.github.io/nexus-ide/`

The URL is expected from the repository owner and project name. It should be treated as live only after the GitHub Actions deployment succeeds and the URL loads in a browser.

## What is published

- `index.html` — responsive project showcase
- `assets/` — favicon and animated founder banner
- `docs/PROJECT-REPORT.md` — product and architecture report
- `LICENSE` — Apache License 2.0

The website clearly labels the application as a blueprint. It does not imply that the NEXUS runtime, CLI, agent orchestration, or integrations are already implemented.