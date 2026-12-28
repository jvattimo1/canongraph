# Corvid Health: Technology Due Diligence Findings

## Architecture

Corvid Health hosts its claims platform on AWS. The platform is containerized, and it suffered two sev-1 outages in 2026, both traced to a misconfigured load balancer. The company also uses dbt for data transformations. Test coverage on the claims engine is roughly 62%.

## Team

Ms. Priya Raman described the codebase as mature. She has run engineering at Corvid Health since 2019. Marcus Lind and Aisha Noor split the data engineering work. Aisha Noor is a contractor employed by Brightwave Consulting. Key-person risk on the data pipelines is moderate.

## Security

Corvid Health relies on Okta for single sign-on. It also depends on CrowdStrike for endpoint protection. The SOC 2 Type II report for 2025 was clean, with one exception relating to access reviews.
