param(
    [string]$Metadata = (Join-Path $PSScriptRoot 'cargo-windows-metadata.json'),
    [string]$Destination = (Join-Path $PSScriptRoot '../licenses'),
    [switch]$Offline
)

$ErrorActionPreference = 'Stop'
# Windows PowerShell 5 can otherwise negotiate legacy TLS for HTTPS requests.
# This flag affects only the collector's .NET process, never system settings.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$op13Utf8 = [Text.UTF8Encoding]::new($false)
$op13MetadataPath = [IO.Path]::GetFullPath($Metadata)
$op13Metadata = Get-Content -LiteralPath $op13MetadataPath -Encoding UTF8 -Raw | ConvertFrom-Json
$op13Licenses = [IO.Path]::GetFullPath($Destination)
New-Item -ItemType Directory -Path $op13Licenses -Force | Out-Null
$op13Resolved = [Collections.Generic.HashSet[string]]::new()
foreach ($op13Node in $op13Metadata.resolve.nodes) { [void]$op13Resolved.Add($op13Node.id) }
$op13Packages = @($op13Metadata.packages | Where-Object { $op13Resolved.Contains($_.id) -and $_.name -ne 'op13-desktop' } | Sort-Object name,version)
$op13Index = [Collections.Generic.List[object]]::new()
$op13Failures = [Collections.Generic.List[string]]::new()
$op13DownloadCache = @{}
$op13DownloadRoutes = @{}

function Write-Op13Json([string]$Path, $Value) {
    [IO.File]::WriteAllText($Path, (ConvertTo-Json -InputObject $Value -Depth 12) + "`n", $op13Utf8)
}

function Get-Op13PublicRoot([string]$Repository) {
    if ($Repository -notmatch '^https://github\.com/([^/]+)/([^/#?]+)') { throw "Unsupported public repository: $Repository" }
    return 'https://github.com/' + $Matches[1] + '/' + $Matches[2].Replace('.git','')
}

function Get-Op13PublicBytes([string]$Url) {
    if ($Url -notmatch '^https://raw\.githubusercontent\.com/[^/]+/[^/]+/[0-9a-f]{40}/') { throw "License URL must pin a public GitHub commit: $Url" }
    if ($op13DownloadCache.ContainsKey($Url)) { return ,$op13DownloadCache[$Url] }
    if ($Offline) { throw "Offline collection needs the retained upstream source file: $Url" }
    $op13Bytes = $null
    $op13LastNetworkError = $null
    foreach ($op13Route in @($Url, ('https://ghproxy.net/' + $Url))) {
        try {
            $op13Request = [Net.HttpWebRequest]::Create($op13Route)
            $op13Request.UserAgent = 'op13-public-license-collector/1.0'
            $op13Request.Timeout = 20000
            $op13Request.ReadWriteTimeout = 20000
            $op13Response = $op13Request.GetResponse()
            try {
                $op13Memory = [IO.MemoryStream]::new()
                try {
                    $op13Response.GetResponseStream().CopyTo($op13Memory)
                    $op13Bytes = $op13Memory.ToArray()
                } finally { $op13Memory.Dispose() }
            } finally { $op13Response.Dispose() }
            $op13DownloadRoutes[$Url] = $op13Route
            break
        } catch { $op13LastNetworkError = $_.Exception.Message }
    }
    if ($null -eq $op13Bytes) { throw "Public license download failed: $Url ($op13LastNetworkError)" }
    if ($op13Bytes.Length -gt 200000 -or $op13Bytes.Length -eq 0) { throw "Unexpected upstream text size: $Url" }
    $op13DownloadCache[$Url] = $op13Bytes
    return ,$op13Bytes
}

function Get-Op13LicenseKinds([string]$Path) {
    $op13Text = [IO.File]::ReadAllText($Path)
    $op13Kinds = [Collections.Generic.List[string]]::new()
    if ($op13Text -match '(?is)Permission is hereby granted.*?THE SOFTWARE IS PROVIDED.*?IN NO EVENT') { $op13Kinds.Add('MIT') }
    if ($op13Text -match '(?is)Apache License.*?Version 2\.0.*?TERMS AND CONDITIONS.*?END OF TERMS AND CONDITIONS') { $op13Kinds.Add('Apache-2.0') }
    if ($op13Text -match '(?is)Boost Software License.*?Version 1\.0.*?THE SOFTWARE IS PROVIDED') { $op13Kinds.Add('BSL-1.0') }
    if ($op13Text -match '(?is)Permission to use, copy, modify, and/or distribute.*?with\s+or\s+without\s+fee.*?AS IS') { $op13Kinds.Add('ISC') }
    if ($op13Text -match '(?is)provided.*?as.is.*?origin of this software.*?altered source versions') { $op13Kinds.Add('Zlib') }
    if ($op13Text -match '(?is)(?:SIL Open Font License|SIL OPEN FONT LICENSE).*?Version 1\.1.*?DISCLAIMER') { $op13Kinds.Add('OFL-1.1') }
    if ($op13Text -match '(?is)UBUNTU FONT LICENCE.*?Version 1\.0.*?DISCLAIMER') { $op13Kinds.Add('Ubuntu-font-1.0') }
    if ($op13Text -match '(?is)UNICODE LICENSE V3.*?Permission is hereby granted.*?THE DATA FILES AND SOFTWARE ARE PROVIDED') { $op13Kinds.Add('Unicode-3.0') }
    if ($op13Text -match '(?is)Redistribution and use in source and binary forms.*?Neither the name.*?THIS SOFTWARE IS PROVIDED') { $op13Kinds.Add('BSD-3-Clause') }
    if ($op13Text -match '(?is)Redistribution and use in source and binary forms.*?THIS SOFTWARE IS PROVIDED') { $op13Kinds.Add('BSD-2-Clause') }
    return $op13Kinds.ToArray()
}

function Get-Op13LicenseChoice([string]$Expression) {
    # Observed Windows expressions use OR groups joined by AND, plus legacy
    # Cargo slash alternatives. Unknown syntax fails instead of being omitted.
    $op13Chosen = [Collections.Generic.List[string]]::new()
    foreach ($op13Group in ($Expression -split '\s+AND\s+')) {
        $op13Alternatives = @(($op13Group -replace '[()]','') -split '\s+OR\s+|/' | ForEach-Object { $_.Trim() })
        if (@($op13Alternatives | Where-Object { $_ -notmatch '^[A-Za-z0-9.-]+$' }).Count) { throw "Unsupported license expression: $Expression" }
        $op13Preferred = @('MIT','Apache-2.0','BSL-1.0','ISC','Zlib','OFL-1.1','Ubuntu-font-1.0','Unicode-3.0','BSD-3-Clause','BSD-2-Clause')
        $op13Term = $op13Preferred | Where-Object { $op13Alternatives -contains $_ } | Select-Object -First 1
        if (-not $op13Term) { throw "No supported license choice: $Expression" }
        if (-not $op13Chosen.Contains($op13Term)) { $op13Chosen.Add($op13Term) }
    }
    return $op13Chosen.ToArray()
}

function Get-Op13Upstream($Package, [string]$DeclaredRevision) {
    $op13Revision = $DeclaredRevision
    $op13Name = 'LICENSE-MIT'
    $op13Reason = 'Exact revision recorded in the published crate .cargo_vcs_info.json.'
    $op13EvidencePath = $null
    if ($Package.repository -match '^https://github.com/emilk/egui') {
        if ($Package.version -ne '0.37.0') { throw 'Unreviewed egui version; update the pinned license evidence.' }
        if ($Package.name -eq 'eframe') {
            if ($DeclaredRevision -ne '3c6eb8261c3293ad9c7ea1ed58487e038860ebef') { throw 'eframe published revision changed.' }
        } else {
            if ($DeclaredRevision -ne '7c0b40402271e8d40cda69f87cf3c2617c2e4382') { throw 'egui published revision changed.' }
            $op13Revision = '841a328ba2dd8f6996beb7189ebb7fc00e668a2a'
            $op13Reason = 'Declared crate revision returns HTTP 404 in the public canonical repository. Use public 0.37.0 release tag peeled to this fixed commit; its MIT text equals accessible eframe 0.37.0 exact-revision MIT text. Do not claim the declared commit was fetched.'
            $op13EvidencePath = 'crates/' + $Package.name + '/Cargo.toml'
        }
    } elseif ($Package.name -eq 'accesskit_winit') { $op13Name = 'LICENSE-APACHE' }
    elseif ($Package.name -in @('gl_generator','khronos_api','spirv','clipboard-win')) { $op13Name = 'LICENSE' }
    elseif ($Package.name -eq 'winapi-x86_64-pc-windows-gnu') {
        if ($Package.version -ne '0.4.0' -or $DeclaredRevision) { throw 'Unreviewed winapi import-library provenance.' }
        $op13Revision = '796a8e6c2971dc2ff1bcff166e6671284f9b5b6b'
        $op13Reason = 'Import-library crate omits .cargo_vcs_info.json. Use public parent winapi 0.3.9 recorded commit and compare x86_64/Cargo.toml with shipped import-library Cargo.toml.orig. Every value except the exact include list must agree; the public list prefixes paths with / and additionally includes LICENSE-MIT and LICENSE-APACHE, omitted from the published crate. Do not claim original crate VCS metadata exists or exact manifests agree.'
        $op13EvidencePath = 'x86_64/Cargo.toml'
    } elseif ($Package.name -notin @('accesskit','accesskit_consumer','accesskit_windows','profiling')) { return $null }
    if ($op13Revision -notmatch '^[0-9a-f]{40}$') { throw "Missing exact public revision for $($Package.name)" }
    $op13Root = Get-Op13PublicRoot $Package.repository
    return [ordered]@{
        filename=$op13Name; revision=$op13Revision; declared_revision=$DeclaredRevision
        url=$op13Root.Replace('https://github.com/','https://raw.githubusercontent.com/') + '/' + $op13Revision + '/' + $op13Name
        revision_selection=$op13Reason; evidence_path=$op13EvidencePath
    }
}

foreach ($op13Package in $op13Packages) {
    # Do not collect private reference-library code or notices into delivery.
    if ($op13Package.source -and $op13Package.source -ne 'registry+https://github.com/rust-lang/crates.io-index') { throw "Unreviewed package source: $($op13Package.name)" }
    if (-not $op13Package.source -and $op13Package.name -notin @('egui_glass','tiny_http')) { throw "Unreviewed path dependency: $($op13Package.name)" }
    $op13Root = Split-Path -Parent $op13Package.manifest_path
    $op13Target = Join-Path $op13Licenses ('cargo/' + $op13Package.name + '-' + $op13Package.version.Replace('+','_'))
    New-Item -ItemType Directory -Path $op13Target -Force | Out-Null
    $op13Vcs = $null; $op13Revision = $null; $op13VcsPath = ''
    $op13VcsFile = Join-Path $op13Root '.cargo_vcs_info.json'
    if (Test-Path -LiteralPath $op13VcsFile -PathType Leaf) {
        $op13Vcs = Get-Content -LiteralPath $op13VcsFile -Raw -Encoding UTF8 | ConvertFrom-Json
        $op13Revision = $op13Vcs.git.sha1; $op13VcsPath = $op13Vcs.path_in_vcs
    }
    $op13Selected = @([IO.Directory]::EnumerateFiles($op13Root) | Where-Object {
        [IO.Path]::GetFileName($_) -match '^(LICENSE|LICENCE|COPYING|NOTICE|COPYRIGHT)([-_.].*)?$'
    })
    if ($op13Package.license_file) {
        $op13Declared = [IO.Path]::GetFullPath((Join-Path $op13Root $op13Package.license_file))
        if (-not $op13Declared.StartsWith($op13Root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Declared license path escapes its package.' }
        if (Test-Path -LiteralPath $op13Declared -PathType Leaf) { $op13Selected += $op13Declared }
    }
    if ($op13Package.name -eq 'epaint_default_fonts') {
        # Font notice names are not limited to LICENSE*: emoji, Hack/Bitstream
        # Vera and the egui-icons subset attribution must be kept too.
        $op13Selected += @([IO.Directory]::EnumerateFiles((Join-Path $op13Root 'fonts'), '*.txt'))
    }
    $op13Selected = @($op13Selected | Sort-Object -Unique)
    $op13Copies = [Collections.Generic.List[string]]::new()
    $op13Sources = [Collections.Generic.List[object]]::new()
    foreach ($op13Source in $op13Selected) {
        $op13Name = [IO.Path]::GetFileName($op13Source)
        $op13RelativeSource = $op13Source.Substring($op13Root.Length + 1).Replace('\','/')
        if ($op13RelativeSource.StartsWith('fonts/')) { $op13Name = 'font-' + $op13Name }
        $op13Destination = Join-Path $op13Target $op13Name
        Copy-Item -LiteralPath $op13Source -Destination $op13Destination -Force
        $op13Relative = 'cargo/' + [IO.Path]::GetFileName($op13Target) + '/' + $op13Name
        $op13Copies.Add($op13Relative)
        $op13Sources.Add([ordered]@{ file=$op13Relative; origin='Published crate text copied verbatim'; package_file=$op13RelativeSource; declared_revision=$op13Revision; bytes=(Get-Item -LiteralPath $op13Destination).Length })
    }
    $op13Chosen = @(Get-Op13LicenseChoice $op13Package.license)
    $op13Kinds = @($op13Copies | ForEach-Object { Get-Op13LicenseKinds (Join-Path $op13Licenses $_) } | Sort-Object -Unique)
    $op13Missing = @($op13Chosen | Where-Object { $op13Kinds -notcontains $_ })
    if ($op13Package.name -eq 'epaint_default_fonts') {
        # Font MIT notices cover their own assets, not the egui crate's code.
        # Require the separate upstream root MIT license even when a font
        # notice already causes the general terms detector to recognize MIT.
        $op13LocalCodeMit = @($op13Sources | Where-Object { $_.package_file -eq 'LICENSE-MIT' })
        if (-not $op13LocalCodeMit.Count) { $op13Missing += 'crate-code-MIT' }
    }
    if ($op13Missing.Count) {
        $op13Upstream = Get-Op13Upstream $op13Package $op13Revision
        if ($op13Upstream) {
            $op13UpstreamPath = Join-Path $op13Target $op13Upstream.filename
            $op13ProvenancePath = Join-Path $op13Target 'upstream-license-provenance.json'
            $op13Retained = $null
            if (Test-Path -LiteralPath $op13ProvenancePath -PathType Leaf) { $op13Retained = Get-Content -LiteralPath $op13ProvenancePath -Encoding UTF8 -Raw | ConvertFrom-Json }
            if (-not ($op13Retained -and $op13Retained.url -eq $op13Upstream.url -and (Test-Path -LiteralPath $op13UpstreamPath -PathType Leaf))) {
                [IO.File]::WriteAllBytes($op13UpstreamPath, (Get-Op13PublicBytes $op13Upstream.url))
                $op13Upstream['download_route'] = $op13DownloadRoutes[$op13Upstream.url]
                if ($op13Upstream.evidence_path) {
                    $op13EvidenceUrl = $op13Upstream.url.Substring(0, $op13Upstream.url.LastIndexOf('/') + 1) + $op13Upstream.evidence_path
                    $op13EvidenceBytes = Get-Op13PublicBytes $op13EvidenceUrl
                    $op13LocalManifest = [IO.File]::ReadAllText((Join-Path $op13Root 'Cargo.toml.orig')).Replace("`r`n","`n")
                    $op13PublicManifest = [Text.Encoding]::UTF8.GetString($op13EvidenceBytes).Replace("`r`n","`n")
                    $op13ExactManifest = $op13LocalManifest -ceq $op13PublicManifest
                    $op13LocalCode = (($op13LocalManifest -split "`n" | Where-Object { $_ -notmatch '^\s*#' }) -join "`n")
                    $op13PublicCode = (($op13PublicManifest -split "`n" | Where-Object { $_ -notmatch '^\s*#' }) -join "`n")
                    $op13PackagingDifference = $null
                    if ($op13Package.name -eq 'winapi-x86_64-pc-windows-gnu') {
                        $op13PublishedInclude = 'include = ["src/*", "lib/*", "Cargo.toml", "build.rs"]'
                        $op13PublicInclude = 'include = ["/src/*", "/lib/*", "/Cargo.toml", "/LICENSE-MIT", "/LICENSE-APACHE", "/build.rs"]'
                        $op13IncludePattern = '(?m)^include\s*=\s*\[[^\r\n]*\]\s*$'
                        $op13LocalInclude = [regex]::Matches($op13LocalCode, $op13IncludePattern)
                        $op13PublicIncludes = [regex]::Matches($op13PublicCode, $op13IncludePattern)
                        if ($op13LocalInclude.Count -ne 1 -or $op13PublicIncludes.Count -ne 1 -or $op13LocalInclude[0].Value.Trim() -cne $op13PublishedInclude -or $op13PublicIncludes[0].Value.Trim() -cne $op13PublicInclude) {
                            throw 'Unreviewed winapi include-list difference.'
                        }
                        $op13LocalOther = [regex]::Replace($op13LocalCode, $op13IncludePattern, 'include = []')
                        $op13PublicOther = [regex]::Replace($op13PublicCode, $op13IncludePattern, 'include = []')
                        if ($op13LocalOther -cne $op13PublicOther) { throw 'Public winapi manifest differs beyond the reviewed include list.' }
                        $op13PackagingDifference = [ordered]@{ field='package.include'; published=$op13PublishedInclude; public_parent=$op13PublicInclude; all_other_manifest_fields_equal=$true }
                    } elseif ($op13LocalCode -cne $op13PublicCode) { throw "Public release manifest differs beyond comments: $($op13Package.name)" }
                    $op13Upstream['manifest_evidence_url']=$op13EvidenceUrl
                    $op13Upstream['manifest_evidence_download_route']=$op13DownloadRoutes[$op13EvidenceUrl]
                    $op13Upstream['public_manifest_equal_except_comments']=($op13LocalCode -ceq $op13PublicCode)
                    $op13Upstream['public_manifest_equal_verbatim_with_crlf_normalized']=$op13ExactManifest
                    if ($op13PackagingDifference) { $op13Upstream['reviewed_packaging_difference']=$op13PackagingDifference }
                    $op13EvidenceName = 'upstream-package-Cargo.toml.txt'
                    [IO.File]::WriteAllBytes((Join-Path $op13Target $op13EvidenceName), $op13EvidenceBytes)
                    $op13Upstream['manifest_evidence_file']='cargo/' + [IO.Path]::GetFileName($op13Target) + '/' + $op13EvidenceName
                }
                Write-Op13Json $op13ProvenancePath $op13Upstream
            } else { $op13Upstream=$op13Retained }
            $op13Relative = 'cargo/' + [IO.Path]::GetFileName($op13Target) + '/' + [IO.Path]::GetFileName($op13UpstreamPath)
            $op13Copies.Add($op13Relative)
            $op13Sources.Add([ordered]@{ file=$op13Relative; origin='Public upstream license text copied verbatim'; url=$op13Upstream.url; declared_revision=$op13Revision; fetched_revision=$op13Upstream.revision; revision_selection=$op13Upstream.revision_selection; bytes=(Get-Item -LiteralPath $op13UpstreamPath).Length; provenance_file='cargo/' + [IO.Path]::GetFileName($op13Target) + '/upstream-license-provenance.json' })
        }
    }
    if ($op13Package.name -eq 'egui_glass') {
        $op13Shader = [IO.File]::ReadAllText((Join-Path $op13Root 'src/mipgen.wgsl'))
        $op13Match = [regex]::Match($op13Shader, '(?ms)^// The MIT License.*?^// SOFTWARE\.\r?$')
        if (-not $op13Match.Success) { throw 'Modified glass shader lacks its full Jam3 MIT notice.' }
        $op13Jam3 = [regex]::Replace($op13Match.Value, '(?m)^// ?', '')
        $op13Jam3Path = Join-Path $op13Target 'Jam3-Gaussian9-LICENSE-MIT.txt'
        [IO.File]::WriteAllText($op13Jam3Path, $op13Jam3.TrimEnd() + "`n", $op13Utf8)
        $op13Relative = 'cargo/' + [IO.Path]::GetFileName($op13Target) + '/Jam3-Gaussian9-LICENSE-MIT.txt'
        $op13Copies.Add($op13Relative)
        $op13Sources.Add([ordered]@{ file=$op13Relative; origin='Full MIT notice retained from modified shader header'; repository='https://github.com/Jam3/glsl-fast-gaussian-blur'; revision='5dbb6e97aa43d4be9369bdd88e835f47023c5e2a'; url='https://github.com/Jam3/glsl-fast-gaussian-blur/blob/5dbb6e97aa43d4be9369bdd88e835f47023c5e2a/9.glsl'; selected_license='MIT' })
    }
    $op13Kinds = @($op13Copies | ForEach-Object { Get-Op13LicenseKinds (Join-Path $op13Licenses $_) } | Sort-Object -Unique)
    $op13Missing = @($op13Chosen | Where-Object { $op13Kinds -notcontains $_ })
    if ($op13Package.name -eq 'epaint_default_fonts') {
        if ($op13Copies -notcontains ('cargo/' + [IO.Path]::GetFileName($op13Target) + '/LICENSE-MIT')) { $op13Missing += 'crate-code-MIT' }
        foreach ($op13FontNotice in @('font-emoji-icon-font-mit-license.txt','font-Hack-Regular.txt','font-egui-icons.txt','font-OFL.txt','font-UFL.txt')) {
            if (-not (Test-Path -LiteralPath (Join-Path $op13Target $op13FontNotice) -PathType Leaf)) { $op13Missing += $op13FontNotice }
        }
    }
    if ($op13Missing.Count) { $op13Failures.Add($op13Package.name + '-' + $op13Package.version + ': ' + ($op13Missing -join ', ')) }
    $op13Index.Add([ordered]@{ name=$op13Package.name; version=$op13Package.version; license=$op13Package.license; selected_license=($op13Chosen -join ' AND '); selected_terms=$op13Chosen; license_files=$op13Copies.ToArray(); file_sources=$op13Sources.ToArray(); repository=$op13Package.repository; source=$op13Package.source; declared_vcs_revision=$op13Revision; path_in_vcs=$op13VcsPath; windows_graph_required=$true; required_texts_complete=($op13Missing.Count -eq 0); missing_required_texts=$op13Missing })
}

Write-Op13Json (Join-Path $op13Licenses 'cargo-index.json') $op13Index.ToArray()
$op13OtherPlatforms = @()
$op13AllMetadata = Join-Path $PSScriptRoot 'cargo-metadata.json'
if (Test-Path -LiteralPath $op13AllMetadata -PathType Leaf) {
    $op13All = Get-Content -LiteralPath $op13AllMetadata -Raw -Encoding UTF8 | ConvertFrom-Json
    $op13OtherPlatforms = @($op13All.packages | Where-Object { $_.name -ne 'op13-desktop' -and -not $op13Resolved.Contains($_.id) } | Sort-Object name,version | ForEach-Object {
        [ordered]@{ name=$_.name; version=$_.version; license=$_.license; windows_graph_required=$false; status='Outside recorded Windows resolved graph; not required for this host delivery, no upstream search performed.' }
    })
}
Write-Op13Json (Join-Path $op13Licenses 'cargo-other-platform-index.json') $op13OtherPlatforms
$op13Lines = @('# Rust dependency licenses', '',
    ('The recorded Windows resolved graph has ' + $op13Resolved.Count + ' packages: this application plus ' + $op13Index.Count + ' third-party dependencies. This conservative inventory includes build dependencies; it does not claim every package is linked into the final EXE.'), '',
    'Each row states the license alternative selected for delivery. AND requirements are retained; selecting MIT from an OR expression does not waive font or Unicode licenses. Original available alternate-license texts and notices are also preserved.', '',
    'Public upstream texts are pinned to commits and recorded in each package upstream-license-provenance.json and cargo-index.json. egui 0.37.0 declared revision 7c0b40402271e8d40cda69f87cf3c2617c2e4382 is unavailable in the public canonical repository; its MIT notice comes from public release 0.37.0 commit 841a328ba2dd8f6996beb7189ebb7fc00e668a2a, with matching manifests apart from one epaint comment. eframe uses its own recorded accessible revision. The winapi import-library crate omits VCS metadata; its public parent manifest agrees except for the recorded include list: public packaging prefixes paths with / and lists both license files that the published crate omitted.', '',
    'Default-font notices include emoji-icon-font, the egui-icons subset, Hack/Bitstream Vera, SIL OFL and Ubuntu Font License. Modified egui_glass also includes the complete Jam3 Gaussian9 MIT notice. No private reference library was incorporated in this host-license delivery.', '',
    ($op13OtherPlatforms.Count.ToString() + ' additional all-platform entries are listed separately in cargo-other-platform-index.json as outside this Windows delivery. Existing archived license directories may remain; they are not required gaps in the Windows inventory.'), '',
    '| Package | Version | Declared license | Selected terms | Texts | Required texts |',
    '| --- | --- | --- | --- | --- | --- |')
$op13Lines += @($op13Index | ForEach-Object { '| ' + $_.name + ' | ' + $_.version + ' | ' + $_.license + ' | ' + $_.selected_license + ' | ' + @($_.license_files).Count + ' | ' + $(if ($_.required_texts_complete) { 'complete' } else { 'MISSING' }) + ' |' })
[IO.File]::WriteAllText((Join-Path $op13Licenses 'RUST-DEPENDENCIES.md'), ($op13Lines -join "`n") + "`n", $op13Utf8)
$op13Summary = [ordered]@{ metadata='reports/' + [IO.Path]::GetFileName($op13MetadataPath); windows_resolved_packages=$op13Resolved.Count; application_excluded='op13-desktop'; windows_dependencies=$op13Index.Count; copied_license_files=@($op13Index | ForEach-Object { $_.license_files }).Count; upstream_packages=@($op13Index | Where-Object { @($_.file_sources | Where-Object { $_.origin -eq 'Public upstream license text copied verbatim' }).Count }).Count; outside_windows_graph=$op13OtherPlatforms.Count; missing_required_texts=$op13Failures.ToArray(); all_windows_required_texts_present=($op13Failures.Count -eq 0); private_libraries_included=$false; cargo_executed=$false; digests_computed=$false }
Write-Op13Json (Join-Path $op13Licenses 'cargo-coverage.json') $op13Summary
$op13Summary | ConvertTo-Json -Depth 6
if ($op13Failures.Count) { throw ('Missing required Windows license text: ' + ($op13Failures -join '; ')) }
