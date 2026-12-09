output "region" {
  description = "Region of the state bucket; the other stacks' backends need it."
  value       = var.region
}

output "state_bucket" {
  description = "S3 bucket that holds the stack's state file."
  value       = aws_s3_bucket.state.bucket
}