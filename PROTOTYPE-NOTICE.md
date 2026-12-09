# Prototype notice

This repository is a prototype. It was built to show how an enterprise context layer (documents, a knowledge graph and search in one database) could work for Piramal Finance, on a small FCU sample.

It is not production ready, and it is not a supported product.

* Provided as is, for evaluation only, with no warranty and no service level.
* It is not covered by MongoDB Technical Support. Questions go to your MongoDB account team.
* Do not deploy it as it is, expose it on a network, or load confidential data into it. It has no authentication, no TLS and no access control.
* 16 of the 20 sample documents are simulated, and each is marked "SIMULATED for PoC". Do not treat their content as facts about Piramal Finance.
* The code has been tested on the sample data only. It has not been security-reviewed, load-tested or tested on your infrastructure.
* No credentials or endpoints are included. Any embedding model or LLM is optional and must be one your security team has approved.

"Production-readiness gaps" in guide/Implementation Guide.md lists what needs to change before any production use.
