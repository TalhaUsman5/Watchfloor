# Cloud app / mailbox abuse (BEC, inbox rules, OAuth consent)
Signals: suspicious inbox forwarding rule, mass download, OAuth app consent, BEC financial fraud.
Tables: CloudAppEvents (ActionType e.g. New-InboxRule, Set-Mailbox), AuditLogs, MicrosoftGraphActivityLogs, EmailEvents.
Steps: 1) Identify the account and the action. 2) List all actions by the account in the time window. 3) Check rule parameters
(ForwardTo, DeleteMessage). 4) Check for sign-ins from the same IP.
ATT&CK: T1114 Email Collection, T1114.003 Email Forwarding Rule, T1098 Account Manipulation, T1528 Steal Application Access Token.
