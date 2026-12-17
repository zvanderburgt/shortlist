type Family = {
  roles: string[];
  keywords?: string[];
};

const domains: Family[][] = [
  // Software, Cloud, Data & IT
  [
    {
      roles: [
        "Software Developer",
        "Software Engineer",
        "Full-Stack Developer",
        "Backend Developer",
        "Frontend Developer",
        "Web Developer",
        "Application Developer",
        "API Developer",
        "Mobile Developer",
      ],
      keywords: [
        "software",
        "developer",
        "programmer",
        "coder",
        "swe",
        "fullstack",
        "backend",
        "frontend",
        "webdev",
        "react",
        "angular",
        "vue",
        "node",
        "python",
        "java",
        "dotnet",
        "csharp",
        "golang",
        "rust",
        "rails",
        "php",
        "typescript",
        "javascript",
      ],
    },
    {
      roles: [
        "DevOps Engineer",
        "Cloud Engineer",
        "Site Reliability Engineer",
        "Platform Engineer",
        "Infrastructure Engineer",
        "Systems Engineer",
        "Integration Engineer",
        "Cloud Architect",
        "Backend Developer",
      ],
      keywords: [
        "devops",
        "sre",
        "cloud",
        "platform",
        "infrastructure",
        "kubernetes",
        "terraform",
        "aws",
        "azure",
        "gcp",
        "devsecops",
      ],
    },
    {
      roles: [
        "Mobile Developer",
        "iOS Developer",
        "Android Developer",
        "Frontend Developer",
        "UI Developer",
        "Web Developer",
        "UX Designer",
        "Product Designer",
        "UI/UX Designer",
      ],
      keywords: [
        "mobile",
        "ios",
        "android",
        "flutter",
        "swift",
        "kotlin",
        "reactnative",
      ],
    },
    {
      roles: [
        "Data Analyst",
        "Data Engineer",
        "Analytics Engineer",
        "Data Scientist",
        "Business Intelligence Analyst",
        "Business Intelligence Developer",
        "Business Analyst",
        "Data Architect",
        "Database Administrator",
      ],
      keywords: [
        "data",
        "analytics",
        "bi",
        "businessintelligence",
        "etl",
        "sql",
        "dba",
        "database",
      ],
    },
    {
      roles: [
        "AI Engineer",
        "AI Application Developer",
        "Machine Learning Engineer",
        "Data Scientist",
        "Data Engineer",
        "Backend Developer",
        "Software Engineer",
      ],
      keywords: [
        "ai",
        "ml",
        "machinelearning",
        "deeplearning",
        "llm",
        "nlp",
        "mlops",
        "computervision",
      ],
    },
    {
      roles: [
        "QA Engineer",
        "Test Automation Engineer",
        "Quality Assurance Analyst",
        "Software Development Engineer in Test",
        "Software Engineer",
      ],
      keywords: ["qa", "sdet", "tester", "testing", "qualityassurance"],
    },
    {
      roles: [
        "Solutions Architect",
        "Software Architect",
        "Technical Lead",
        "Engineering Manager",
        "Software Engineer",
      ],
      keywords: ["architect", "techlead", "engineeringmanager"],
    },
    {
      roles: [
        "Embedded Software Engineer",
        "Firmware Engineer",
        "Systems Engineer",
        "Robotics Engineer",
        "Hardware Engineer",
        "Software Engineer",
      ],
      keywords: ["embedded", "firmware", "robotics", "fpga", "iot"],
    },
    {
      roles: [
        "Cybersecurity Analyst",
        "Security Engineer",
        "Application Security Engineer",
        "Cloud Security Engineer",
        "Information Security Analyst",
        "Network Engineer",
        "Systems Administrator",
      ],
      keywords: [
        "security",
        "cybersecurity",
        "cloudsecurity",
        "infosec",
        "appsec",
        "soc",
        "pentester",
        "penetration",
      ],
    },
    {
      roles: [
        "Product Manager",
        "Technical Product Manager",
        "Product Owner",
        "Project Manager",
        "Technical Project Manager",
        "Scrum Master",
        "Business Analyst",
        "Technical Writer",
        "Solutions Consultant",
        "Sales Engineer",
      ],
      keywords: [
        "productmanager",
        "productowner",
        "scrum",
        "agile",
        "technicalwriter",
      ],
    },
    {
      roles: [
        "IT Support Specialist",
        "Help Desk Technician",
        "Desktop Support Technician",
        "Technical Support Specialist",
        "Systems Administrator",
        "Network Administrator",
        "Network Engineer",
        "IT Manager",
        "Database Administrator",
      ],
      keywords: [
        "itsupport",
        "helpdesk",
        "sysadmin",
        "servicedesk",
        "desktopsupport",
        "networkadmin",
      ],
    },
  ],

  // Design, Creative & Marketing
  [
    {
      roles: [
        "Graphic Designer",
        "UX Designer",
        "UI Designer",
        "UI/UX Designer",
        "Product Designer",
        "Web Designer",
        "UX Researcher",
        "Art Director",
        "Illustrator",
        "Video Editor",
        "Motion Designer",
        "Photographer",
      ],
      keywords: [
        "designer",
        "graphicdesign",
        "ux",
        "ui",
        "illustrator",
        "videoeditor",
        "photographer",
        "creative",
      ],
    },
    {
      roles: [
        "Marketing Coordinator",
        "Marketing Manager",
        "Digital Marketing Specialist",
        "SEO Specialist",
        "Brand Manager",
        "Product Marketing Manager",
        "Communications Specialist",
        "Public Relations Specialist",
        "Social Media Manager",
        "Content Writer",
        "Copywriter",
        "Event Coordinator",
      ],
      keywords: [
        "marketing",
        "seo",
        "sem",
        "brand",
        "communications",
        "publicrelations",
        "socialmedia",
        "copywriter",
        "contentwriter",
      ],
    },
  ],

  // Sales, Customer Service & Retail
  [
    {
      roles: [
        "Sales Representative",
        "Inside Sales Representative",
        "Account Executive",
        "Account Manager",
        "Business Development Representative",
        "Sales Development Representative",
        "Sales Manager",
        "Sales Engineer",
        "Solutions Consultant",
      ],
      keywords: [
        "sales",
        "accountexecutive",
        "accountmanager",
        "bdr",
        "sdr",
        "businessdevelopment",
      ],
    },
    {
      roles: [
        "Customer Service Representative",
        "Customer Support Specialist",
        "Call Centre Agent",
        "Client Services Coordinator",
        "Customer Success Manager",
        "Customer Success Specialist",
        "Technical Support Specialist",
      ],
      keywords: [
        "customerservice",
        "customersupport",
        "callcentre",
        "callcenter",
        "customersuccess",
        "csr",
        "csm",
      ],
    },
    {
      roles: [
        "Retail Sales Associate",
        "Cashier",
        "Merchandiser",
        "Store Manager",
        "Retail Supervisor",
      ],
      keywords: ["retail", "cashier", "merchandiser", "storemanager"],
    },
  ],

  // Healthcare & Clinical
  [
    {
      roles: [
        "Registered Nurse",
        "Registered Practical Nurse",
        "Licensed Practical Nurse",
        "Nurse Practitioner",
        "Community Health Nurse",
        "Clinical Nurse Educator",
        "Public Health Nurse",
      ],
      keywords: ["nurse", "nursing", "rn", "rpn", "lpn"],
    },
    {
      roles: [
        "Personal Support Worker",
        "Home Support Worker",
        "Health Care Aide",
        "Community Support Worker",
        "Developmental Service Worker",
        "Care Coordinator",
      ],
      keywords: ["psw", "caregiver", "healthcare", "supportworker"],
    },
    {
      roles: [
        "Physiotherapist",
        "Physiotherapy Assistant",
        "Occupational Therapist",
        "Kinesiologist",
        "Rehabilitation Assistant",
        "Speech-Language Pathologist",
        "Respiratory Therapist",
        "Massage Therapist",
      ],
      keywords: ["physio", "therapist", "rehab", "rehabilitation"],
    },
    {
      roles: ["Pharmacist", "Pharmacy Technician", "Pharmacy Assistant"],
      keywords: ["pharmacy", "pharmacist"],
    },
    {
      roles: [
        "Dental Assistant",
        "Dental Hygienist",
        "Dental Receptionist",
        "Dentist",
      ],
      keywords: ["dental", "dentist", "orthodontic"],
    },
    {
      roles: [
        "Medical Office Assistant",
        "Medical Receptionist",
        "Unit Clerk",
        "Medical Administrative Assistant",
        "Clinical Research Coordinator",
        "Care Coordinator",
      ],
      keywords: ["medicaloffice", "clinic", "unitclerk"],
    },
    {
      roles: [
        "Medical Laboratory Technologist",
        "Medical Laboratory Assistant",
        "Medical Radiation Technologist",
        "Sonographer",
        "Phlebotomist",
      ],
      keywords: [
        "medicallab",
        "radiology",
        "sonographer",
        "phlebotomist",
        "ultrasound",
      ],
    },
    {
      roles: [
        "Physician",
        "Paramedic",
        "Dietitian",
        "Optometrist",
        "Veterinarian",
        "Veterinary Technician",
      ],
      keywords: [
        "doctor",
        "physician",
        "paramedic",
        "emt",
        "dietitian",
        "nutritionist",
        "vet",
        "veterinary",
      ],
    },
  ],

  // Skilled Trades, Construction & Manufacturing
  [
    {
      roles: [
        "Electrician",
        "Industrial Electrician",
        "Electrical Apprentice",
        "Electrical Technician",
        "Maintenance Electrician",
        "Instrumentation Technician",
      ],
      keywords: ["electrician", "electricalapprentice"],
    },
    {
      roles: [
        "Plumber",
        "Pipefitter",
        "Steamfitter",
        "HVAC Technician",
        "Refrigeration Mechanic",
        "Sheet Metal Worker",
      ],
      keywords: ["plumber", "plumbing", "hvac", "pipefitter", "refrigeration"],
    },
    {
      roles: [
        "Carpenter",
        "Construction Labourer",
        "Framer",
        "Cabinetmaker",
        "Construction Supervisor",
        "Site Superintendent",
        "Roofer",
        "Painter",
        "Drywaller",
        "Glazier",
        "Mason",
        "Ironworker",
        "Heavy Equipment Operator",
        "Crane Operator",
      ],
      keywords: [
        "carpenter",
        "construction",
        "framer",
        "roofer",
        "drywall",
        "masonry",
        "ironworker",
        "laborer",
        "labourer",
      ],
    },
    {
      roles: [
        "Welder",
        "Fabricator",
        "Machinist",
        "CNC Operator",
        "Tool and Die Maker",
        "Sheet Metal Worker",
      ],
      keywords: ["welder", "welding", "machinist", "cnc", "fabricator"],
    },
    {
      roles: [
        "Millwright",
        "Industrial Mechanic",
        "Maintenance Technician",
        "Heavy Equipment Mechanic",
        "Automotive Service Technician",
        "Diesel Mechanic",
        "Auto Body Technician",
        "Aircraft Maintenance Engineer",
      ],
      keywords: [
        "millwright",
        "mechanic",
        "automotive",
        "diesel",
        "maintenance",
      ],
    },
    {
      roles: [
        "Production Worker",
        "Assembler",
        "Machine Operator",
        "Quality Inspector",
        "Production Supervisor",
        "Manufacturing Technician",
      ],
      keywords: [
        "production",
        "assembler",
        "manufacturing",
        "factory",
        "machineoperator",
      ],
    },
  ],

  // Engineering & Physical Sciences
  [
    {
      roles: [
        "Civil Engineer",
        "Civil Engineering Technologist",
        "Structural Engineer",
        "Surveyor",
        "Construction Estimator",
        "Project Engineer",
        "Urban Planner",
        "GIS Analyst",
      ],
      keywords: ["civil", "structural", "surveyor", "estimator"],
    },
    {
      roles: [
        "Mechanical Engineer",
        "Mechanical Designer",
        "Mechanical Engineering Technologist",
        "CAD Technician",
        "Industrial Engineer",
        "Manufacturing Engineer",
        "Quality Engineer",
        "Process Engineer",
        "Project Engineer",
      ],
      keywords: [
        "mechanical",
        "cad",
        "industrialengineer",
        "manufacturingengineer",
        "processengineer",
      ],
    },
    {
      roles: [
        "Electrical Engineer",
        "Controls Engineer",
        "Automation Engineer",
        "Electronics Technician",
        "Instrumentation Technician",
        "Hardware Engineer",
        "Robotics Engineer",
      ],
      keywords: [
        "electricalengineer",
        "controls",
        "automation",
        "plc",
        "electronics",
      ],
    },
    {
      roles: [
        "Chemical Engineer",
        "Environmental Engineer",
        "Environmental Scientist",
        "Environmental Technician",
        "Biologist",
        "Chemist",
        "Geologist",
        "Research Assistant",
        "Laboratory Technician",
        "Biomedical Engineer",
      ],
      keywords: [
        "chemical",
        "environmental",
        "biologist",
        "chemist",
        "geologist",
        "scientist",
        "laboratory",
        "biomedical",
      ],
    },
  ],

  // Accounting, Finance & Banking
  [
    {
      roles: [
        "Accountant",
        "Bookkeeper",
        "Accounting Clerk",
        "Payroll Administrator",
        "Accounts Payable Clerk",
        "Accounts Receivable Clerk",
        "Billing Specialist",
        "Financial Analyst",
        "Controller",
        "Auditor",
        "Tax Specialist",
      ],
      keywords: [
        "accountant",
        "accounting",
        "bookkeeper",
        "bookkeeping",
        "payroll",
        "cpa",
        "audit",
        "auditor",
        "tax",
        "controller",
      ],
    },
    {
      roles: [
        "Financial Advisor",
        "Bank Teller",
        "Mortgage Specialist",
        "Credit Analyst",
        "Insurance Advisor",
        "Claims Adjuster",
        "Underwriter",
        "Investment Analyst",
        "Risk Analyst",
        "Financial Analyst",
        "Actuary",
      ],
      keywords: [
        "financial",
        "banking",
        "bank",
        "mortgage",
        "credit",
        "insurance",
        "underwriter",
        "investment",
        "actuary",
      ],
    },
  ],

  // Business, Administration, HR & Operations
  [
    {
      roles: [
        "Administrative Assistant",
        "Office Administrator",
        "Executive Assistant",
        "Receptionist",
        "Office Manager",
        "Data Entry Clerk",
        "Project Coordinator",
        "Operations Coordinator",
      ],
      keywords: [
        "admin",
        "administrative",
        "receptionist",
        "office",
        "dataentry",
        "executiveassistant",
        "clerk",
      ],
    },
    {
      roles: [
        "Human Resources Coordinator",
        "HR Generalist",
        "Recruiter",
        "Talent Acquisition Specialist",
        "Human Resources Manager",
        "Compensation Analyst",
        "Training Coordinator",
      ],
      keywords: [
        "hr",
        "humanresources",
        "recruiter",
        "recruiting",
        "talentacquisition",
        "peopleops",
      ],
    },
    {
      roles: [
        "Project Manager",
        "Project Coordinator",
        "Program Manager",
        "Program Coordinator",
        "Operations Manager",
        "Operations Analyst",
        "Operations Coordinator",
        "Business Analyst",
        "Management Consultant",
        "Strategy Analyst",
        "General Manager",
        "Branch Manager",
      ],
      keywords: [
        "projectmanager",
        "programmanager",
        "operations",
        "consultant",
        "strategy",
      ],
    },
    {
      roles: [
        "Property Manager",
        "Leasing Agent",
        "Real Estate Agent",
        "Building Superintendent",
        "Facilities Coordinator",
      ],
      keywords: ["property", "leasing", "realestate", "realtor"],
    },
  ],

  // Legal & Compliance
  [
    {
      roles: [
        "Legal Assistant",
        "Law Clerk",
        "Paralegal",
        "Lawyer",
        "Compliance Officer",
        "Contract Administrator",
      ],
      keywords: [
        "legal",
        "law",
        "paralegal",
        "lawyer",
        "attorney",
        "compliance",
      ],
    },
  ],

  // Logistics, Supply Chain & Transportation
  [
    {
      roles: [
        "Warehouse Associate",
        "Material Handler",
        "Forklift Operator",
        "Shipper Receiver",
        "Order Picker",
        "Warehouse Supervisor",
        "Warehouse Manager",
        "Inventory Coordinator",
      ],
      keywords: [
        "warehouse",
        "forklift",
        "shipping",
        "receiving",
        "materialhandler",
        "orderpicker",
      ],
    },
    {
      roles: [
        "Logistics Coordinator",
        "Supply Chain Analyst",
        "Supply Chain Coordinator",
        "Inventory Coordinator",
        "Procurement Specialist",
        "Buyer",
        "Operations Manager",
        "Customs Broker",
        "Fleet Manager",
      ],
      keywords: [
        "logistics",
        "supplychain",
        "procurement",
        "inventory",
        "buyer",
        "purchasing",
        "customs",
      ],
    },
    {
      roles: [
        "Truck Driver",
        "Delivery Driver",
        "Bus Driver",
        "Courier",
        "Dispatcher",
      ],
      keywords: [
        "driver",
        "truck",
        "trucker",
        "courier",
        "delivery",
        "dispatcher",
      ],
    },
  ],

  // Education, Social Services & Public Sector
  [
    {
      roles: [
        "Teacher",
        "Elementary School Teacher",
        "Secondary School Teacher",
        "Educational Assistant",
        "Early Childhood Educator",
        "Tutor",
        "Instructor",
        "Professor",
        "Corporate Trainer",
        "Instructional Designer",
        "Academic Advisor",
        "Librarian",
      ],
      keywords: [
        "teacher",
        "teaching",
        "educator",
        "tutor",
        "ece",
        "instructor",
        "professor",
        "trainer",
        "librarian",
      ],
    },
    {
      roles: [
        "Social Worker",
        "Case Manager",
        "Mental Health Counsellor",
        "Youth Worker",
        "Child and Youth Worker",
        "Addictions Counsellor",
        "Community Support Worker",
        "Community Outreach Coordinator",
      ],
      keywords: [
        "socialworker",
        "counsellor",
        "counselor",
        "youthworker",
        "casemanager",
        "mentalhealth",
      ],
    },
    {
      roles: [
        "Policy Analyst",
        "Program Coordinator",
        "Program Manager",
        "Community Outreach Coordinator",
        "Fundraising Coordinator",
        "Grant Writer",
        "Urban Planner",
      ],
      keywords: [
        "policy",
        "nonprofit",
        "fundraising",
        "grantwriter",
        "outreach",
      ],
    },
  ],

  // Hospitality & Culinary
  [
    {
      roles: [
        "Cook",
        "Chef",
        "Sous Chef",
        "Line Cook",
        "Baker",
        "Pastry Chef",
        "Kitchen Manager",
      ],
      keywords: ["cook", "chef", "baker", "kitchen", "culinary"],
    },
    {
      roles: [
        "Restaurant Manager",
        "Server",
        "Bartender",
        "Barista",
        "Food Service Supervisor",
      ],
      keywords: [
        "restaurant",
        "server",
        "waiter",
        "waitress",
        "bartender",
        "barista",
        "foodservice",
      ],
    },
    {
      roles: [
        "Hotel Manager",
        "Front Desk Agent",
        "Housekeeper",
        "Concierge",
        "Guest Services Agent",
        "Flight Attendant",
        "Travel Agent",
      ],
      keywords: [
        "hotel",
        "hospitality",
        "frontdesk",
        "housekeeper",
        "concierge",
      ],
    },
  ],

  // Facilities, Cleaning & Grounds
  [
    {
      roles: [
        "Cleaner",
        "Custodian",
        "Janitor",
        "Facilities Coordinator",
        "Building Operator",
      ],
      keywords: ["cleaner", "cleaning", "custodian", "janitor", "facilities"],
    },
    {
      roles: [
        "Landscaper",
        "Groundskeeper",
        "Horticulturist",
        "Farm Worker",
        "Greenhouse Worker",
      ],
      keywords: ["landscaper", "grounds", "farm", "greenhouse", "horticulture"],
    },
  ],

  // Security & Emergency Services
  [
    {
      roles: [
        "Security Guard",
        "Loss Prevention Officer",
        "Security Supervisor",
        "Firefighter",
        "Police Officer",
        "Correctional Officer",
      ],
      keywords: [
        "securityguard",
        "lossprevention",
        "firefighter",
        "police",
        "correctional",
      ],
    },
  ],

  // Personal Care & Wellness
  [
    {
      roles: [
        "Personal Trainer",
        "Fitness Instructor",
        "Hairstylist",
        "Esthetician",
        "Massage Therapist",
      ],
      keywords: [
        "fitness",
        "personaltrainer",
        "hairstylist",
        "barber",
        "esthetician",
      ],
    },
  ],
];

const families = domains.flat();

// Curated cross-section shown on focus before typing, covering common roles across sectors.
const featuredRoles = [
  "Software Developer",
  "Full-Stack Developer",
  "Registered Nurse",
  "Electrician",
  "Accountant",
  "Project Manager",
  "Data Analyst",
  "Teacher",
  "Administrative Assistant",
  "Customer Service Representative",
  "Sales Representative",
  "Marketing Coordinator",
  "Warehouse Associate",
  "Mechanical Engineer",
  "Human Resources Coordinator",
  "Graphic Designer",
  "Operations Manager",
  "Personal Support Worker",
  "Truck Driver",
  "Cook",
];

export const roles = [
  ...new Set([
    ...featuredRoles,
    ...families.map((group) => group.roles[0]),
    ...families.flatMap((group) => group.roles),
  ]),
];

export const fold = (s: string) =>
  s
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/[^\p{L}\p{N}+#]/gu, "");

const wordsOf = (s: string) =>
  s
    .toLowerCase()
    .split(/[\s/,-]+/)
    .map(fold)
    .filter(Boolean);

export const roleAliases = new Map<string, readonly string[]>(
  Object.entries({
    rn: ["registerednurse"],
    nurse: ["registerednurse", "registeredpracticalnurse", "nursepractitioner"],
    rpn: ["registeredpracticalnurse"],
    lpn: ["licensedpracticalnurse"],
    np: ["nursepractitioner"],
    psw: ["personalsupportworker"],
    ece: ["earlychildhoodeducator"],
    ot: ["occupationaltherapist"],
    pt: ["physiotherapist"],
    slp: ["speechlanguagepathologist"],
    doctor: ["physician"],
    vet: ["veterinarian"],
    cpa: ["accountant"],
    hr: ["hrgeneralist", "humanresourcescoordinator", "humanresourcesmanager"],
    hrcoordinator: ["humanresourcescoordinator"],
    hrmanager: ["humanresourcesmanager"],
    csr: ["customerservicerepresentative"],
    csm: ["customersuccessmanager"],
    bdr: ["businessdevelopmentrepresentative"],
    sdr: ["salesdevelopmentrepresentative"],
    ae: ["accountexecutive"],
    ea: ["executiveassistant"],
    swe: ["softwareengineer", "softwaredeveloper"],
    dev: [
      "softwaredeveloper",
      "fullstackdeveloper",
      "backenddeveloper",
      "frontenddeveloper",
    ],
    programmer: ["softwaredeveloper", "softwareengineer"],
    fullstackengineer: ["fullstackdeveloper"],
    frontendengineer: ["frontenddeveloper"],
    backendengineer: ["backenddeveloper"],
    sre: ["sitereliabilityengineer"],
    qa: ["qaengineer", "qualityassuranceanalyst", "testautomationengineer"],
    sdet: ["softwaredevelopmentengineerintest"],
    ml: ["machinelearningengineer"],
    mle: ["machinelearningengineer"],
    ai: ["aiengineer", "aiapplicationdeveloper"],
    bi: ["businessintelligenceanalyst", "businessintelligencedeveloper"],
    dba: ["databaseadministrator"],
    pm: ["productmanager", "projectmanager"],
    po: ["productowner"],
    ba: ["businessanalyst"],
    ux: ["uxdesigner", "uiuxdesigner"],
    ui: ["uidesigner", "uideveloper", "uiuxdesigner"],
    attorney: ["lawyer"],
    realtor: ["realestateagent"],
    callcenteragent: ["callcentreagent"],
    constructionlaborer: ["constructionlabourer"],
    mentalhealthcounselor: ["mentalhealthcounsellor"],
    addictionscounselor: ["addictionscounsellor"],
  }),
);

const levelPrefix =
  /^(?:(?:senior|sr\.?|junior|jr\.?|lead|staff|principal|associate|intermediate|mid[- ]?level|entry[- ]?level|graduate|intern|co[- ]?op|head of|chief|assistant|trainee)\s+)+/i;

function matchTarget(target: string) {
  const rawKey = fold(target);
  const stripped = target.replace(levelPrefix, "").trim();
  const strippedKey = fold(stripped);
  const aliasKeys = new Set(
    [
      rawKey,
      strippedKey,
      ...(roleAliases.get(rawKey) ?? []),
      ...(roleAliases.get(strippedKey) ?? []),
    ].filter(Boolean),
  );

  let matched: Array<{ domain: Family[]; family: Family }> = [];

  // 1. Exact role or alias match.
  for (const domain of domains)
    for (const family of domain)
      if (family.roles.some((r) => aliasKeys.has(fold(r))))
        matched.push({ domain, family });

  // 2. Whole-title containment match (e.g. "Commercial Electrician", "Tax Accountant", "Medical Sales Representative").
  if (!matched.length && strippedKey) {
    const targetWords = new Set(wordsOf(stripped));
    for (const domain of domains)
      for (const family of domain) {
        const hit = family.roles.some((r) => {
          const rWords = wordsOf(r);
          return rWords.length > 0 && rWords.every((w) => targetWords.has(w));
        });
        if (hit) matched.push({ domain, family });
      }
  }

  // 3. Domain keyword fallback scored by longest matching keyword (e.g. "Senior React Developer", "ICU Nurse", "Data Entry Specialist").
  if (!matched.length && strippedKey) {
    const targetWords = new Set(wordsOf(stripped));
    let bestScore = 0;
    const scored: Array<{ domain: Family[]; family: Family; score: number }> =
      [];
    for (const domain of domains)
      for (const family of domain) {
        let score = 0;
        for (const kw of family.keywords ?? []) {
          if (
            targetWords.has(kw) ||
            (kw.length >= 5 && strippedKey.includes(kw))
          )
            score = Math.max(score, kw.length);
        }
        if (score > 0) {
          scored.push({ domain, family, score });
          bestScore = Math.max(bestScore, score);
        }
      }
    matched = scored
      .filter((entry) => entry.score === bestScore)
      .map(({ domain, family }) => ({ domain, family }));
  }

  const direct = [...new Set(matched.flatMap((m) => m.family.roles))];
  const domainSet = new Set(matched.map((m) => m.domain));
  const directSet = new Set(direct.map(fold));
  const broader = [
    ...new Set(
      [...domainSet]
        .flatMap((domain) => domain.flatMap((family) => family.roles))
        .filter((r) => !directSet.has(fold(r))),
    ),
  ];

  return {
    excludeKeys: new Set([rawKey, strippedKey].filter(Boolean)),
    direct,
    broader,
  };
}

function interleave(lists: string[][], exclude: Set<string>): string[] {
  const result: string[] = [];
  const seen = new Set<string>(exclude);
  const maxLen = lists.reduce((n, l) => Math.max(n, l.length), 0);
  for (let i = 0; i < maxLen; i++) {
    for (const list of lists) {
      const item = list[i];
      if (!item) continue;
      const key = fold(item);
      if (seen.has(key)) continue;
      seen.add(key);
      result.push(item);
    }
  }
  return result;
}

export function adjacentOptions(targets: string[]): string[] {
  if (!targets.length) return [];
  const matches = targets.map(matchTarget);
  const exclude = new Set<string>();
  for (const m of matches) for (const k of m.excludeKeys) exclude.add(k);

  const tier1 = interleave(
    matches.map((m) => m.direct),
    exclude,
  );
  const seenTier1 = new Set([...exclude, ...tier1.map(fold)]);
  const tier2 = interleave(
    matches.map((m) => m.broader),
    seenTier1,
  );
  return [...tier1, ...tier2];
}

export function suggestions(targets: string[], chosen: string[]) {
  const picked = new Set(chosen.map(fold));
  return adjacentOptions(targets)
    .filter((r) => !picked.has(fold(r)))
    .slice(0, 6);
}
