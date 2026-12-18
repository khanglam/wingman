# Packaging for Wingman.app (see packaging/bundle.sh). Output: packaging/build/Wingman.app
#
#   make app-adhoc   ad-hoc signature: builds and verifies, touches no keychain. macOS permission grants do NOT
#                    survive a rebuild (the signature is a hash of the code).
#   make app         signs with the stable local identity (creates it on first use: see packaging/local-identity.sh).
#                    Grants survive rebuilds.
#   make identity-status / make forget-identity   inspect / remove that identity and its keychain file.
#
# Variables: EXTRAS="voice" (optional dependency groups), DEFAULT_CMD=live (what a double click runs).
.PHONY: app app-adhoc clean identity-status forget-identity

app:
	SIGN=local packaging/bundle.sh

app-adhoc:
	SIGN=adhoc packaging/bundle.sh

clean:
	rm -rf packaging/build

identity-status:
	packaging/local-identity.sh status

forget-identity:
	packaging/local-identity.sh remove
