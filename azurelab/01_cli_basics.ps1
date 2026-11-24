# ==============================================================================
# 01 - Azure CLI & PowerShell Basics
# Objective: Verify Azure CLI installation, check help/output flags, and test
#            PowerShell variables in the terminal before using notebooks.
# ==============================================================================

# 1. Check Azure CLI version and installed extensions
az --version

# 2. Inspect available subcommands and flags for any service
az group --help
az storage account create --help

# 3. Practice PowerShell variables and string interpolation
$prefix = "azlab"
$location = "uksouth"
$rgName = "rg-$prefix-demo"

Write-Host "Target Resource Group: $rgName in $location"

# 4. Compare output formats (json, table, tsv, yaml)
# Example once logged in:
# az account list --output table