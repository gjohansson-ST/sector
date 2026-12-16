[![Sector Alarm](custom_components/sector/brand/logo.png)](https://www.sectoralarm.se/)

[![HACS](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge)](https://github.com/hacs/integration)
[![Repo size](https://img.shields.io/github/repo-size/gjohansson-ST/sector?style=for-the-badge)](https://github.com/gjohansson-ST/sector)
[![Latest release](https://img.shields.io/github/release/gjohansson-ST/sector?style=for-the-badge)](https://github.com/gjohansson-ST/sector/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/gjohansson-ST/sector/total?style=for-the-badge)](https://github.com/gjohansson-ST/sector/releases/latest)
![Stars](https://img.shields.io/github/stars/gjohansson-ST/sector?style=for-the-badge)
![Issues or Pull Requests](https://img.shields.io/github/issues/gjohansson-ST/sector?style=for-the-badge)
[![License](https://img.shields.io/github/license/gjohansson-ST/sector?style=for-the-badge)](LICENSE)

[![Made for Home Assistant](https://img.shields.io/badge/Made_for-Home%20Assistant-blue?style=for-the-badge&logo=homeassistant)](https://github.com/home-assistant)

[![Discord](https://img.shields.io/discord/872446427664625664?style=for-the-badge&label=Discord&cacheSeconds=3600)](https://discord.gg/EG7cWFQMGW)

# Sector Alarm integration for Home Assistant

This integration connects Home Assistant with the Sector Alarm system allowing monitoring and control directly from Home Assistant (officially supported in Sweden and expected to work in other regions).

## Supported features ##
- ✅ Alarm control
- ✅ Door lock
- ✅ Smart Plugs
- ✅ Temperature sensors
- ✅ Humidity sensors
- ✅ Various binary sensors

## Important notes ##

On alarm installations which are not wired, make sure you take the binary sensor `Online` into account to ensure the alarm state is a trusted state. The entity for alarm panel can only be armed/disarmed on alarms which are online.

<!-- ha-marketplace:exclude-start -->

## Installation ##

**Minimum Required Home Assistant version:** 2026.11

### Option 1: Home Assistant Marketplace (recommended)

Open the Sector repository in the Marketplace and install the integration:

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=gjohansson-ST&repository=sector)

After installation, restart Home Assistant. Then start the setup flow using the button below, or go to **Settings → Devices & services → Add integration** and search for **Sector Alarm**.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=sector)

### Option 2: Manual ###

1. Download the [latest release](https://github.com/gjohansson-ST/sector/releases/latest)
2. In your Home Assistant configuration directory, create folder `custom_components` if it doesn’t already exist
3. Inside `custom_components`, create a folder named `sector`
4. Copy all release files from `custom_components/sector` into `homeassistant/custom_components/sector`.
5. Restart Home Assistant

The file structure should look like below when completed:
```
homeassistant/
└── custom_components/
    └── sector/
        ├── __init__.py
        ├── ...
```

<!-- ha-marketplace:exclude-end -->

## Configuration options ##
| Configuration        | Required | Description                   |
|----------------------| -------- | ----------------------------- |
| Username             | **Yes**  | Sets the e-mail user address for your Sector alarm account.|
| Password             | **Yes**  | Sets the password for your Sector alarm account.|
| Ignore ”Quick Arming”| No       | *Default: false* <br> Ignore the "Quick Arming" Sector alarm setting and always require PIN-code when arming.|

## Contributing & Support ##

This integration is actively maintained, and help and ideas are always welcome.

If you encounter any issues, bugs, or unexpected behavior, please don’t hesitate to open an [issue](https://github.com/gjohansson-ST/sector/issues) on GitHub, or make a post in the [discord](https://discord.gg/EG7cWFQMGW) channel.

## Maintainers

- [OathMeadow](https://github.com/OathMeadow)
- [gjohansson-ST](https://github.com/gjohansson-ST)

### Previous maintainers

Big thanks to:

- [garnser](https://github.com/garnser)
