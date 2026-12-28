"""Names whose TYPE is not a matter of opinion (CanonGraph 2.5): countries and world regions.

WHY. Measured on a real folder (docs/cg2/GRAPH_REVIEW_R2.md): countries were filed as
organizations — a sheet's "Country" column is typed by its heading, but prose puts a country where
an organization goes ("sales in Norway grew", "Singapore and Greece are the fastest-growing markets")
and the extractor, asked for organizations, took them. A country node typed organization then
takes organization edges (competitor_of, customer_of) that are simply false.

WHAT. A closed list — the ISO 3166 short names people write, common alternate spellings, and the
world regions business documents use — checked by exact (case-insensitive) name. An extractor
finding whose name is on the list is retyped to `place` when the memory declares it; a relationship
whose endpoint was retyped and no longer fits its declared endpoints is dropped (it was a claim
about an organization that is not one). Deterministic; no model.
"""
from __future__ import annotations

import re
from typing import Optional

COUNTRIES = """
Afghanistan|Albania|Algeria|Andorra|Angola|Antigua and Barbuda|Argentina|Armenia|Australia|Austria|
Azerbaijan|Bahamas|Bahrain|Bangladesh|Barbados|Belarus|Belgium|Belize|Benin|Bhutan|Bolivia|
Bosnia and Herzegovina|Botswana|Brazil|Brunei|Bulgaria|Burkina Faso|Burundi|Cabo Verde|Cape Verde|
Cambodia|Cameroon|Canada|Central African Republic|Chad|Chile|China|Colombia|Comoros|Congo|
Costa Rica|Croatia|Cuba|Cyprus|Czechia|Czech Republic|Denmark|Djibouti|Dominica|
Dominican Republic|Ecuador|Egypt|El Salvador|Equatorial Guinea|Eritrea|Estonia|Eswatini|Ethiopia|
Fiji|Finland|France|Gabon|Gambia|Georgia|Germany|Ghana|Greece|Grenada|Guatemala|Guinea|
Guinea-Bissau|Guyana|Haiti|Honduras|Hong Kong|Hungary|Iceland|India|Indonesia|Iran|Iraq|Ireland|
Israel|Italy|Ivory Coast|Jamaica|Japan|Jordan|Kazakhstan|Kenya|Kiribati|Kosovo|Kuwait|Kyrgyzstan|
Laos|Latvia|Lebanon|Lesotho|Liberia|Libya|Liechtenstein|Lithuania|Luxembourg|Macau|Madagascar|
Malawi|Malaysia|Maldives|Mali|Malta|Marshall Islands|Mauritania|Mauritius|Mexico|Micronesia|
Moldova|Monaco|Mongolia|Montenegro|Morocco|Mozambique|Myanmar|Namibia|Nauru|Nepal|Netherlands|
New Zealand|Nicaragua|Niger|Nigeria|North Korea|North Macedonia|Norway|Oman|Pakistan|Palau|
Palestine|Panama|Papua New Guinea|Paraguay|Peru|Philippines|Poland|Portugal|Puerto Rico|Qatar|
Romania|Russia|Russian Federation|Rwanda|Saint Lucia|Samoa|San Marino|Saudi Arabia|Senegal|
Serbia|Seychelles|Sierra Leone|Singapore|Slovakia|Slovenia|Solomon Islands|Somalia|South Africa|
South Korea|South Sudan|Spain|Sri Lanka|Sudan|Suriname|Sweden|Switzerland|Syria|Taiwan|
Tajikistan|Tanzania|Thailand|Timor-Leste|Togo|Tonga|Trinidad and Tobago|Tunisia|Turkey|Türkiye|
Turkmenistan|Tuvalu|Uganda|Ukraine|United Arab Emirates|UAE|United Kingdom|UK|Great Britain|
Britain|England|Scotland|Wales|Northern Ireland|United States|United States of America|USA|
Uruguay|Uzbekistan|Vanuatu|Vatican City|Venezuela|Vietnam|Viet Nam|Yemen|Zambia|Zimbabwe|
Greenland|Faroe Islands|Gibraltar|Bermuda|Cayman Islands|Jersey|Guernsey|Isle of Man|Panama Canal|
Saint Kitts and Nevis|St Kitts and Nevis|St. Kitts and Nevis|St Kitts|St. Kitts|Saint Kitts|
St Lucia|St. Lucia|Saint Vincent and the Grenadines|British Virgin Islands|Cook Islands|Niue
"""
REGIONS = """
Europe|Asia|Africa|North America|South America|Latin America|Oceania|Antarctica|Middle East|
Scandinavia|Nordics|Benelux|Baltics|Balkans|EMEA|APAC|LATAM|DACH|MENA|Asia Pacific|Asia-Pacific|
Southeast Asia|South East Asia|East Asia|Central Asia|Western Europe|Eastern Europe|
Northern Europe|Southern Europe|Central Europe|Sub-Saharan Africa|West Africa|East Africa|
North Africa|Southern Africa|Caribbean|Central America|Gulf|Arctic|Mediterranean|
Gulf of Mexico|North Sea|Baltic Sea|Red Sea|Black Sea|South China Sea|Persian Gulf|
Strait of Hormuz|Suez Canal|EEA|European Economic Area|Indo-Pacific|Western Hemisphere
"""


def _names(block: str) -> frozenset:
    return frozenset(" ".join(x.split()).casefold() for x in block.replace("\n", "").split("|")
                     if x.strip())


_COUNTRY_SET = _names(COUNTRIES)
_REGION_SET = _names(REGIONS)
_PLACES = _COUNTRY_SET | _REGION_SET


def place_kind(name: str) -> Optional[str]:
    """'country' / 'region' when `name` is on the list, else None."""
    n = " ".join(str(name or "").split()).casefold()
    if n.startswith("the "):
        n = n[4:]
    if n in _COUNTRY_SET:
        return "country"
    if n in _REGION_SET:
        return "region"
    return None


def is_place(name: str) -> bool:
    n = " ".join(str(name or "").split()).casefold()
    return (n[4:] if n.startswith("the ") else n) in _PLACES


# ── CG 2.7: software technologies (docs/cg2/GRAPH_REVIEW_R4.md) ─────────────────────────────
#
# A hand review of a real folder found programming languages, frameworks, databases and cloud
# services filed as ORGANIZATIONS (the universal schema has no technology type, so the extractor
# reached for the nearest one). A closed list of names that are a technology and not a company,
# plus the shapes cloud services take ("AWS Lambda", "Amazon Macie", "Azure Functions"). A vendor
# that is also a company (Microsoft, Salesforce, MongoDB Inc) is deliberately NOT here.
TECHNOLOGIES = """
Python|Java|JavaScript|TypeScript|Golang|Rust|C#|C++|Kotlin|Scala|Ruby|PHP|Perl|SQL|.NET|
.NET Core|ASP.NET|Node.js|NodeJS|React|React Native|Angular|AngularJS|Vue|Vue.js|Svelte|Django|
Flask|FastAPI|Spring Boot|Ruby on Rails|Laravel|Next.js|Postgres|PostgreSQL|MySQL|MariaDB|
SQLite|MongoDB|Redis|Cassandra|DynamoDB|Elasticsearch|OpenSearch|Kafka|RabbitMQ|
BigQuery|Redshift|Spark|Hadoop|Airflow|dbt|Kubernetes|K8s|K8S|Docker|Terraform|
Ansible|Helm|Jenkins|GitHub Actions|GitLab CI|CircleCI|CloudFormation|CDK|AWS CDK|ECS|EKS|EC2|
S3|RDS|SQS|SNS|Fargate|CloudWatch|CloudFront|Route 53|VPC|Grafana|Prometheus|Kibana|
Logstash|Nginx|Linux|Windows Server|Ubuntu|GraphQL|gRPC|OAuth|SAML|LLM|LLMs|GPT-4|TensorFlow|
PyTorch|scikit-learn|Pandas|NumPy|Jupyter|Tableau|Power BI|Excel|SharePoint|Git|Bitbucket|Jira|
Confluence|MongoDB Atlas|ElastiCache|Kinesis|SageMaker|Cognito|API Gateway|Step Functions|
AppSync
"""
_TECH_SET = _names(TECHNOLOGIES)
_CLOUD_SERVICE = re.compile(r"^(?:AWS|Amazon|Azure|Microsoft Azure|Google Cloud|GCP)\s+[A-Z0-9]\S*"
                            r"(?:\s+\S+){0,2}$")


def is_technology(name: str) -> bool:
    """Is `name` a software technology (a language, framework, database, tool or a cloud
    service), never a company? Exact list match, or "AWS/Amazon/Azure/Google Cloud <Product>"."""
    n = " ".join(str(name or "").split())
    return n.casefold() in _TECH_SET or bool(_CLOUD_SERVICE.match(n))


# Organizations universally known by their acronym, which a memory need not spell out
# (admission.WHY_ACRONYM leaves them alone): international bodies, national agencies, the large
# audit firms and banks. Deliberately short; an acronym not here is judged by the memory.
KNOWN_ACRONYMS = """
UN|EU|NATO|IMO|IMF|WHO|WTO|OECD|OPEC|ILO|ICAO|IAEA|UNESCO|UNICEF|UNHCR|UNOPS|WFP|ASEAN|G7|G20|
OFAC|NIST|SEC|FCA|PRA|FDA|FTC|DOJ|DOD|DHS|FBI|CIA|NSA|NASA|NOAA|IRS|HMRC|ICO|CMA|ECB|BIS|FATF|
USCG|CBP|ICE|TSA|FEMA|EPA|MOD|NHS|BBC|FIFA|IOC|
KPMG|PwC|EY|BDO|RSM|IBM|SAP|HP|BP|AWS|GCP|HSBC|UBS|ING|BBVA|MUFG|BNP|JPMorgan|DNV|ABS|IACS
"""
_KNOWN_ACRONYMS = frozenset(x.strip() for x in KNOWN_ACRONYMS.replace("\n", "").split("|")
                            if x.strip())


def is_known_acronym(name: str) -> bool:
    """Is `name` (exact, case-sensitive) an organization universally known by its acronym?"""
    return " ".join(str(name or "").split()) in _KNOWN_ACRONYMS
