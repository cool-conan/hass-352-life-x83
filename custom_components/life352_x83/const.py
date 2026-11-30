"""Constants for the 352-life integration."""

from datetime import timedelta

DOMAIN = "life352_x83"
INTEGRATION_NAME = "352-life"
PLATFORMS = ["fan", "switch", "sensor", "binary_sensor"]

CONF_AIR_TOKEN = "air_token"
CONF_DEVICE_MAC = "device_mac"
CONF_COMPANY_CODE = "company_code"
CONF_DEVICE_TYPE = "device_type"
CONF_AUTH_CODE = "auth_code"
CONF_CONNECTION = "connection"
CONF_LAN_HOST = "lan_host"
CONNECTION_LAN = "lan"
CONNECTION_CLOUD = "cloud"
LAN_SOCKET_LOCK = f"{DOMAIN}_lan_socket_lock"

UPDATE_INTERVAL = timedelta(seconds=30)
