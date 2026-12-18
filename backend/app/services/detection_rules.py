DETECTION_RULES = [

    {
        "rule_id": "DET-001",
        "title": "Suspicious PowerShell Activity",

        "description": (
            "Detects suspicious PowerShell execution "
            "or encoded PowerShell commands."
        ),

        "keywords": [
            "powershell",
            "encoded command"
        ],

        "severity": "High",

        "mitre_technique": "T1059.001",
        "mitre_technique_name": "PowerShell",

        "category": "Command and Scripting Interpreter"
    },

    {
        "rule_id": "DET-004",
        "title": "Brute Force Attack",

        "description": (
            "Detects repeated failed authentication attempts "
            "that may indicate a brute-force attack."
        ),

        "keywords": [
            "brute force",
            "failed login attempts",
            "multiple failed login"
        ],

        "severity": "High",

        "mitre_technique": "T1110",
        "mitre_technique_name": "Brute Force",

        "category": "Credential Access"
    },

    {
        "rule_id": "DET-005",
        "title": "Suspicious File Execution",

        "description": (
            "Detects suspicious executable or script file execution "
            "that may indicate malware activity."
        ),

        "keywords": [
            ".exe",
            ".bat",
            ".cmd",
            ".vbs",
            ".js",
            "malware",
            "suspicious executable",
            "ransomware"
        ],

        "severity": "High",

        "mitre_technique": "T1204.002",
        "mitre_technique_name": "Malicious File",

        "category": "Execution"
    },

    {
        "rule_id": "DET-002",
        "title": "High Severity Security Event",

        "description": (
            "Detects security logs that are already "
            "classified as high severity."
        ),

        "severity_match": "High",

        "severity": "High",

        "mitre_technique": None,
        "mitre_technique_name": None,

        "category": "Security Event"
    },

    {
        "rule_id": "DET-003",
        "title": "Suspicious Email Activity",

        "description": (
            "Detects suspicious email-related activity "
            "using common email indicators."
        ),

        "keywords": [
            "email",
            "gmail",
            "@"
        ],

        "severity": "Medium",

        "mitre_technique": None,
        "mitre_technique_name": None,

        "category": "Email Security"
    }

]