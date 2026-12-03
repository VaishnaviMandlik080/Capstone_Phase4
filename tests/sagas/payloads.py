def onboarding_payload(device_id: str = "SAGA-RTR-01") -> dict[str, str]:
    return {
        "device_id": device_id,
        "name": "Saga Test Router",
        "device_type": "router",
        "ip_address": "192.168.20.1",
        "status": "online",
    }
