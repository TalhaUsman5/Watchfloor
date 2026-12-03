# Suspicious sign-in / account compromise
Signals: impossible travel, unfamiliar sign-in properties, anomalous token, password spray, MFA fatigue.
Tables: SigninLogs, AADNonInteractiveUserSignInLogs, AADUserRiskEvents, AADRiskyUsers, IdentityLogonEvents.
Steps: 1) Pull the alert and its entities (SecurityAlert.Entities, AlertEvidence) to get the account UPN, IP and time.
2) List sign-ins for the UPN around the alert time; note IPAddress, Location, AppDisplayName, ResultType, UserAgent.
3) Find other accounts that signed in from the same IP. 4) Check risk events for the UPN.
Containment (needs approval): revoke sessions, disable the user, block the IP.
ATT&CK: T1078 Valid Accounts, T1110 Brute Force, T1621 MFA Request Generation, T1550 Use Alternate Authentication Material.
