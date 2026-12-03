# Credential theft (LSASS access, Mimikatz, credential dumping)
Signals: LSASS memory access, mimikatz command lines (sekurlsa::logonpasswords), procdump on lsass, SAM hive export.
Tables: DeviceProcessEvents, DeviceEvents (OpenProcessApiCall), DeviceFileEvents, IdentityLogonEvents, SecurityAlert.
Steps: 1) Identify the device and the account that ran the tool. 2) List accounts that logged on to that device (exposed creds).
3) Look for later logons with those accounts on other devices (pass-the-hash / lateral movement).
ATT&CK: T1003 OS Credential Dumping, T1003.001 LSASS Memory, T1550.002 Pass the Hash, T1558 Steal or Forge Kerberos Tickets.
