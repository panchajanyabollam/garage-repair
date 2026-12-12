# Module: cdn. CloudFront in front of the ALB: free HTTPS on *.cloudfront.net (no domain needed yet),
# WebSockets for Retell's Custom LLM connection, and static asset caching for the web app.
# Optional custom domain: pass aliases + an ACM certificate (us-east-1).
locals {
  caching_disabled  = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # managed: CachingDisabled
  caching_optimized = "658327ea-f89d-4fab-a63d-7e88639e58f6" # managed: CachingOptimized
  # managed: AllViewerAndCloudFrontHeaders-2022-06. Forwards the viewer's Host and CloudFront-Forwarded-Proto,
  # so the app (Clerk's sign-in redirects) sees https://<distribution> and not the internal ALB address.
  all_viewer_cf = "33f36d7e-f396-46d9-90e0-52428a34d9dc"
}

resource "aws_cloudfront_distribution" "this" {
  enabled         = true
  comment         = var.name
  aliases         = var.aliases
  price_class     = "PriceClass_100"
  is_ipv6_enabled = true
  web_acl_id      = var.web_acl_arn
  http_version    = "http2and3"

  origin {
    domain_name = var.alb_dns_name
    origin_id   = "alb"
    custom_origin_config {
      http_port                = 80
      https_port               = 443
      origin_protocol_policy   = "http-only"
      origin_ssl_protocols     = ["TLSv1.2"]
      origin_read_timeout      = 60
      origin_keepalive_timeout = 60
    }
    custom_header {
      name  = "X-Origin-Verify"
      value = var.origin_secret
    }
  }

  default_cache_behavior {
    target_origin_id         = "alb"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
    cached_methods           = ["GET", "HEAD"]
    cache_policy_id          = local.caching_disabled
    origin_request_policy_id = local.all_viewer_cf
    compress                 = true
  }

  ordered_cache_behavior {
    path_pattern           = "/_next/static/*"
    target_origin_id       = "alb"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    cache_policy_id        = local.caching_optimized
    compress               = true
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = var.certificate_arn == null
    acm_certificate_arn            = var.certificate_arn
    ssl_support_method             = var.certificate_arn == null ? null : "sni-only"
    minimum_protocol_version       = var.certificate_arn == null ? "TLSv1" : "TLSv1.2_2021"
  }
}
