# The account ID makes the login page's domain unique across AWS
data "aws_caller_identity" "current" {}

resource "aws_cognito_user_pool" "main" {
  name = var.name

  # Invite-only: users exist only when an admin (this config) creates them
  admin_create_user_config {
    allow_admin_create_user_only = true
  }

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  password_policy {
    minimum_length    = 12
    require_lowercase = true
    require_uppercase = true
    require_numbers   = true
    require_symbols   = false
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  tags = {
    Name = var.name
  }
}

# Cognito's hosted login page lives at https://<domain>.auth.<region>.amazoncognito.com;
# the prefix must be unique in the region, so it includes the account ID
resource "aws_cognito_user_pool_domain" "main" {
  domain       = "${var.name}-${data.aws_caller_identity.current.account_id}"
  user_pool_id = aws_cognito_user_pool.main.id

  # The newer "managed login" pages, which take the branding below
  managed_login_version = 2
}

# The login page in Tripwire's style: near-black page, dark gray form with the Tripwire logo, dark
# input fields, orange button and links. Colors and layout are in files/cognito-login-branding.json
# (the full settings Cognito expects); the logo and favicon are uploaded as files. Every app client that shows the login page
# needs its own branding: the browser login (Laminar and the Tripwire UI) and the MCP login.
resource "aws_cognito_managed_login_branding" "login" {
  for_each = {
    alb = aws_cognito_user_pool_client.alb.id
    mcp = aws_cognito_user_pool_client.mcp.id
  }

  user_pool_id = aws_cognito_user_pool_domain.main.user_pool_id # needs the domain to exist first
  client_id    = each.value
  settings     = file("${path.module}/files/cognito-login-branding.json")

  asset {
    category   = "FORM_LOGO"
    color_mode = "LIGHT"
    extension  = "SVG"
    bytes      = filebase64("${path.module}/files/tripwire-logo.svg")
  }

  asset {
    category   = "FAVICON_SVG"
    color_mode = "LIGHT"
    extension  = "SVG"
    bytes      = filebase64("${path.module}/files/cognito-favicon.svg")
  }
}

resource "aws_cognito_user_pool_client" "alb" {
  name         = "${var.name}-alb"
  user_pool_id = aws_cognito_user_pool.main.id

  # The ALB needs a client secret to exchange the login code for tokens
  generate_secret = true

  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  supported_identity_providers         = ["COGNITO"]

  # The ALB's fixed path for finishing a login
  callback_urls = ["https://${local.laminar_domain}/oauth2/idpresponse"]

  # Where Cognito's sign-out sends the browser back
  logout_urls = [local.tripwire_url]
}

resource "aws_cognito_user" "laminar" {
  for_each = toset(var.laminar_users)

  user_pool_id             = aws_cognito_user_pool.main.id
  username                 = each.value
  desired_delivery_mediums = ["EMAIL"]

  attributes = {
    email          = each.value
    email_verified = true
  }
}
# MCP: coding agents (Claude Code and others) log users in to the Tripwire MCP server with this
# pool, through the app client below. The agents send the MCP URL as `resource` (RFC 8707),
# Cognito puts it in the token's `aud`, and the server checks that and the app client.
#
# Cognito only accepts that if the URL is one of the pool's resource servers: without it, the login
# page works but swapping the code for a token fails (invalid_grant). So this resource server only
# names the MCP URL. Its one scope is there because a resource server is meant to have scopes; no
# client is allowed it, and nothing asks for it (asking for it would bring back invalid_target).
resource "aws_cognito_resource_server" "mcp" {
  identifier   = local.mcp_url # the same string the server gets as MCP_PUBLIC_URL (tripwire.tf)
  name         = "${var.name}-mcp"
  user_pool_id = aws_cognito_user_pool.main.id

  scope {
    scope_name        = "unused"
    scope_description = "Not granted to any client: this resource server only names the MCP URL"
  }
}

locals {
  # The local port coding agents listen on for the end of the login. CALLBACK_PORT in
  # signals/backend/tripwire/mcp_server/settings.py must match.
  mcp_callback_port = 53682

  # Codex's login callback ends in an ID computed from the MCP URL: the first 9 bytes of its
  # SHA-256, base64url without padding (callback_id_from_server_url in Codex's
  # codex-rs/rmcp-client/src/oauth_callback.rs). 9 bytes are exactly the first 12 base64
  # characters. The API computes the same value for the install script.
  codex_callback_id = replace(replace(substr(base64sha256(local.mcp_url), 0, 12), "+", "-"), "/", "_")
}

resource "aws_cognito_user_pool_client" "mcp" {
  name         = "${var.name}-mcp"
  user_pool_id = aws_cognito_user_pool.main.id

  # Public client: it runs on each user's machine, where a secret can't be kept, so the login uses
  # PKCE instead
  generate_secret = false

  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  # openid and email let the server look up who the user is
  allowed_oauth_scopes         = ["openid", "email"]
  supported_identity_providers = ["COGNITO"]

  # The agents listen on a fixed local port for the end of the login: Claude Code
  # (claude mcp add ... --callback-port) and Codex (callback_port and callback_url in its
  # config.toml, written by the install script)
  callback_urls = [
    "http://localhost:${local.mcp_callback_port}/callback",
    "http://localhost:${local.mcp_callback_port}/callback/${local.codex_callback_id}",
  ]

  # Access tokens last an hour; the agent renews them with the refresh token, so users log in
  # again only after 30 days
  access_token_validity  = 1
  id_token_validity      = 1
  refresh_token_validity = 30
  token_validity_units {
    access_token  = "hours"
    id_token      = "hours"
    refresh_token = "days"
  }
}
