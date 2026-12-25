# Security

## Protect local configuration

- Keep `config.yaml`, `state.json`, logs, and virtual environments out of
  version control.
- Restrict configuration and state permissions to the account that runs the
  bot. Configuration includes node addresses and custom message text.
- Use a dedicated service account and grant it write access only to the
  configured state and log locations.

## Network exposure

- Run the Meshtastic TCP interface only on a trusted local network.
- Do not expose the node's TCP management interface to the public internet.
- Prefer USB serial when the node is local and the service account can access
  the device.
- Use a firewall or network segmentation to limit which hosts can connect.

## Dependency and runtime safety

- Install dependencies from `requirements.txt` in a dedicated virtual
  environment.
- Keep Python, Meshtastic, and PyYAML updated from trusted sources.
- Review dependency and configuration changes before deployment.
- Run `--dry-run` before enabling a new message list or schedule.

## Reporting vulnerabilities

Do not publish exploit details or private node configuration in a public issue.
Use GitHub private vulnerability reporting for `luminouselements/scripts` when
available. Otherwise, contact the repository owner privately and include the
affected file, impact, and a minimal reproduction that does not disclose
private network data.
