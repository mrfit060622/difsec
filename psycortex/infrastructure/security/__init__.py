"""Security-adjacent infrastructure: at-rest encryption for credentials stored in the database
(dpapi.py) and the read-side overlay config.py uses to prefer DB-stored credentials over
plaintext .env values (credential_store.py)."""
