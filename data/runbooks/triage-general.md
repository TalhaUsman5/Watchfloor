# General Tier-1 triage method for an incident question
1) Read the question and its context; extract every entity (account, host, IP, file, hash, URL, process, time).
2) Start from SecurityAlert / SecurityIncident / AlertEvidence / AlertInfo: find the alert(s) that mention the entity.
3) Use the alert's Entities JSON to pivot to related entities. 4) Pivot into raw logs only for what the alerts lack.
5) Answer with the specific value asked for (one IP, one account, one file name); avoid long enumerations.
6) Cite the query ids whose results support the answer.
