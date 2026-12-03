# Phishing email / malicious link click
Signals: malicious URL click, phishing email delivered, malicious attachment.
Tables: EmailEvents, EmailUrlInfo, EmailAttachmentInfo, UrlClickEvents, CloudAppEvents.
Steps: 1) Get NetworkMessageId, sender, recipients and subject. 2) List all recipients of the same sender/subject.
3) Check UrlClickEvents for clicks on the URL and the users who clicked. 4) Check sign-ins of users who clicked.
ATT&CK: T1566 Phishing, T1566.001 Spearphishing Attachment, T1566.002 Spearphishing Link.
