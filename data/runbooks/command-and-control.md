# Command and control / suspicious outbound connections
Signals: beaconing, connections to known-bad IPs or domains, threat-intel matches, DNS to rare domains.
Tables: DeviceNetworkEvents (RemoteIP, RemoteUrl, RemotePort, InitiatingProcessFileName), ThreatIntelligenceIndicator.
Steps: 1) Get the remote IP or domain from the alert entities. 2) Find all devices that contacted it and when.
3) Identify the initiating process and its parent. Containment (needs approval): block the IP or domain.
ATT&CK: T1071 Application Layer Protocol, T1105 Ingress Tool Transfer, T1573 Encrypted Channel.
