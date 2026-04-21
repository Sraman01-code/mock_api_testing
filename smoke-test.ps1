param(
  [string]$BaseUrl = "http://127.0.0.1:8000"
)

$ErrorActionPreference = "Stop"

$Health = Invoke-RestMethod -Uri "$BaseUrl/api/health"
$LoginBody = @{ email = "admin@example.com"; password = "password123" } | ConvertTo-Json
$Login = Invoke-RestMethod -Method Post -Uri "$BaseUrl/api/auth/login" -ContentType "application/json" -Body $LoginBody
$Users = Invoke-RestMethod -Uri "$BaseUrl/api/users" -Headers @{ Authorization = "Bearer $($Login.access_token)" }
$Products = Invoke-RestMethod -Uri "$BaseUrl/api/products?q=keyboard"
$OpenApi = Invoke-RestMethod -Uri "$BaseUrl/openapi.json"

[pscustomobject]@{
  Health = $Health.status
  Token = $Login.access_token
  Users = $Users.meta.total
  Products = $Products.meta.total
  OpenApi = $OpenApi.openapi
}
