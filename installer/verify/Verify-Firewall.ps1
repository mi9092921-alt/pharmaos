# Verify-Firewall.ps1 — gate G11, read-only on the live install.
#
# Proves the Windows firewall lets the pharmacy's own subnet reach the gateway and
# nothing else, that the database is not exposed, and that the rules point at this
# install rather than a previous one. The upgrade and uninstall halves need a
# scratch install, so they come back as RAW with the exact thing to look at.
#
#   powershell -ExecutionPolicy Bypass -File installer\verify\Verify-Firewall.ps1

param(
    [string]$Root,
    # 9443 is the till gateway (multi-till design §6): it only exists once the gateway
    # is turned on, so it is a port to check, not a permanent open port.
    [string[]]$GatewayPorts = @('443', '8443', '9443'),
    [string]$DatabasePort = '5432'
)

. (Join-Path $PSScriptRoot 'Verify-Common.ps1')

Assert-Administrator
$p = Get-PharmaOsPaths -Root $Root
Write-Output ('GATE G11 on ' + $p.Root)

$inbound = @(Get-NetFirewallRule -Direction Inbound -Enabled True -ErrorAction SilentlyContinue)
# every rule whose name says PharmaOS; an empty set is a FAIL below, not a clean run
$gateway = @($inbound | Where-Object { $_.DisplayName -match 'PharmaOS' })

Write-Raw -Id 'G11.0' -Name 'pharmaos-rules' -Text (($gateway | ForEach-Object { $_.DisplayName + ' [' + $_.Profile + ']' }) -join ' | ')

# 1 — a gateway rule exists per configured port, inbound, TCP, allow
foreach ($port in $GatewayPorts) {
    $rule = @($gateway | Where-Object {
            $pf = $_ | Get-NetFirewallPortFilter
            ($pf.LocalPort -contains $port) -and ($pf.Protocol -eq 'TCP')
        })
    $found = $rule.Count -gt 0
    Write-Check -Id ('G11.1/' + $port) -Name 'gateway-rule-exists' -Expected ('inbound TCP allow on ' + $port) `
        -Actual $(if ($found) { (@($rule | ForEach-Object { $_.DisplayName }) -join ',') } else { 'no rule' }) -Pass $found
    if (-not $found) { continue }

    $action = [string]$rule[0].Action
    Write-Check -Id ('G11.2/' + $port) -Name 'gateway-rule-allows' -Expected 'Allow' -Actual $action -Pass ($action -eq 'Allow')

    $addr = @($rule | Get-NetFirewallAddressFilter)
    $subnetOnly = @($addr | Where-Object { $_.RemoteAddress -contains 'LocalSubnet' }).Count -gt 0
    $anywhere = @($addr | Where-Object { $_.RemoteAddress -contains 'Any' }).Count -gt 0
    Write-Check -Id ('G11.3/' + $port) -Name 'gateway-rule-scope' -Expected 'LocalSubnet only' `
        -Actual $(if ($anywhere) { 'Any' } elseif ($subnetOnly) { 'LocalSubnet' } else { (@($addr | ForEach-Object { $_.RemoteAddress }) -join ',') }) `
        -Pass ($subnetOnly -and -not $anywhere) `
        -Detail 'R1 is LAN-only; a rule that says Any exposes the pharmacy to the internet'

    $profiles = [string]$rule[0].Profile
    Write-Check -Id ('G11.4/' + $port) -Name 'gateway-rule-profile' -Expected 'Private (or Domain,Private)' `
        -Actual $profiles -Pass ($profiles -match 'Private')
}

# 2 — the rules belong to this install, not a previous path
$appRules = @($gateway | Where-Object { $_ | Get-NetFirewallApplicationFilter | ForEach-Object { $_.Program } })
foreach ($rule in $appRules) {
    $program = ($rule | Get-NetFirewallApplicationFilter).Program
    if ([string]::IsNullOrWhiteSpace($program) -or $program -eq 'Any') { continue }
    $underRoot = $program.StartsWith($p.Root, [StringComparison]::OrdinalIgnoreCase)
    Write-Check -Id ('G11.5/' + $rule.DisplayName) -Name 'rule-points-at-this-install' -Expected ('program under ' + $p.Root) `
        -Actual $program -Pass $underRoot
}

# 3 — the database is not reachable from the network
$dbRules = @($inbound | Where-Object {
        $pf = $_ | Get-NetFirewallPortFilter
        ($pf.LocalPort -contains $DatabasePort) -and ([string]$_.Action -eq 'Allow')
    })
$dbOpen = @($dbRules | Where-Object {
        $af = $_ | Get-NetFirewallAddressFilter
        ($af.RemoteAddress -contains 'Any') -or ($af.RemoteAddress -contains 'LocalSubnet')
    })
Write-Check -Id 'G11.6' -Name 'database-not-exposed' -Expected ('no allow rule for ' + $DatabasePort + ' from the network') `
    -Actual $(if ($dbOpen.Count -eq 0) { 'none' } else { (@($dbOpen | ForEach-Object { $_.DisplayName }) -join ',') }) `
    -Pass ($dbOpen.Count -eq 0)

# 4 — the listening side agrees with the rules
$listening = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
        Where-Object { $_.LocalPort -in ($GatewayPorts + @(2019, $DatabasePort)) })
$public = @($listening | Where-Object { $_.LocalAddress -notin @('127.0.0.1', '::1') })
Write-Raw -Id 'G11.7' -Name 'listeners' -Text (($listening | ForEach-Object { $_.LocalAddress + ':' + $_.LocalPort }) -join ' ')
Write-Check -Id 'G11.8' -Name 'no-unexpected-public-listener' -Expected ('only the gateway ports outside loopback, never ' + $DatabasePort + ' or 2019') `
    -Actual $(if (@($public | Where-Object { $_.LocalPort -in @($DatabasePort, 2019) }).Count -eq 0) { 'none' } else { 'database or admin port listening on a network address' }) `
    -Pass (@($public | Where-Object { $_.LocalPort -in @($DatabasePort, 2019) }).Count -eq 0)

# 5 — what this gate cannot decide on a live install
Write-Raw -Id 'G11.9' -Name 'upgrade' -Text 'install over an existing install into the same path and confirm the rule set is identical afterwards (needs a scratch install)'
Write-Raw -Id 'G11.10' -Name 'uninstall' -Text 'uninstall and confirm no PharmaOS rule and no listener remains (needs a scratch install)'
Write-Raw -Id 'G11.11' -Name 'multi-interface' -Text 'with two interfaces up (LAN + a second NIC), confirm the rule still scopes to LocalSubnet and the gateway does not answer on the second one'

Write-Summary -Gate 'G11'
