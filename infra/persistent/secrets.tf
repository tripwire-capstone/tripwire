# Laminar's and Tripwire's secrets. `tripwire destroy` removes them with everything else.

# Each is 32 random bytes as 64 hex characters
resource "random_id" "shared_secret_token" {
  byte_length = 32
}

# Encrypts stored provider keys; a new value makes them unreadable
resource "random_id" "aead_secret_key" {
  byte_length = 32
}

# Encrypts Better Auth's signing key; a new value breaks every login
resource "random_id" "auth_secret" {
  byte_length = 32
}

# Tripwire's encryption key for the API keys saved on its Settings page (TRIPWIRE_SECRET_KEY);
# a new value makes them unreadable, like aead_secret_key
resource "random_id" "tripwire_secret_key" {
  byte_length = 32
}

resource "aws_ssm_parameter" "shared_secret_token" {
  name        = "/${var.name}/laminar/shared_secret_token"
  description = "Shared between Laminar's frontend and app-server; both must hold the same value."
  type        = "SecureString"
  value       = random_id.shared_secret_token.hex
}

resource "aws_ssm_parameter" "aead_secret_key" {
  name        = "/${var.name}/laminar/aead_secret_key"
  description = "Laminar's encryption key for stored secrets; both containers must hold the same value."
  type        = "SecureString"
  value       = random_id.aead_secret_key.hex
}

resource "aws_ssm_parameter" "auth_secret" {
  name        = "/${var.name}/laminar/auth_secret"
  description = "Signs Laminar's login sessions; used as both NEXTAUTH_SECRET and BETTER_AUTH_SECRET."
  type        = "SecureString"
  value       = random_id.auth_secret.hex
}

resource "aws_ssm_parameter" "tripwire_secret_key" {
  name        = "/${var.name}/tripwire/secret_key"
  description = "Encrypts the API keys saved on Tripwire's Settings page; every Tripwire service holds the same value."
  type        = "SecureString"
  value       = random_id.tripwire_secret_key.hex
}
