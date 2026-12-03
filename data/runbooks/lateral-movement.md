# Lateral movement
Signals: remote service creation, PsExec, WMI, RDP from unusual hosts, SMB admin share access, overpass-the-hash.
Tables: DeviceLogonEvents (LogonType RemoteInteractive/Network), DeviceNetworkEvents (ports 445, 3389, 5985), IdentityLogonEvents,
IdentityDirectoryEvents, DeviceProcessEvents.
Steps: 1) From the alert get source and destination device and account. 2) Build the hop sequence by time.
3) Check each destination for follow-on activity (new processes, persistence).
ATT&CK: T1021 Remote Services, T1021.001 RDP, T1021.002 SMB/Windows Admin Shares, T1570 Lateral Tool Transfer.
