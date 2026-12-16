const families = [
  [
    "Registered Nurse",
    "Registered Practical Nurse",
    "Licensed Practical Nurse",
    "Nurse Practitioner",
    "Community Health Nurse",
    "Clinical Nurse Educator",
  ],
  [
    "Electrician",
    "Industrial Electrician",
    "Electrical Apprentice",
    "Electrical Technician",
    "Maintenance Electrician",
  ],
  [
    "Accountant",
    "Bookkeeper",
    "Accounting Clerk",
    "Payroll Administrator",
    "Accounts Payable Clerk",
    "Financial Analyst",
  ],
  [
    "Teacher",
    "Elementary School Teacher",
    "Secondary School Teacher",
    "Educational Assistant",
    "Tutor",
    "Early Childhood Educator",
  ],
  [
    "Warehouse Associate",
    "Material Handler",
    "Forklift Operator",
    "Shipper Receiver",
    "Order Picker",
    "Warehouse Supervisor",
  ],
  [
    "Customer Service Representative",
    "Customer Support Specialist",
    "Call Centre Agent",
    "Client Services Coordinator",
    "Customer Success Manager",
  ],
  ["Cook", "Chef", "Sous Chef", "Line Cook", "Baker", "Kitchen Manager"],
  [
    "Personal Support Worker",
    "Home Support Worker",
    "Health Care Aide",
    "Community Support Worker",
    "Developmental Service Worker",
  ],
  [
    "Social Worker",
    "Case Manager",
    "Mental Health Counsellor",
    "Youth Worker",
    "Addictions Counsellor",
  ],
  [
    "Physiotherapist",
    "Physiotherapy Assistant",
    "Occupational Therapist",
    "Kinesiologist",
    "Rehabilitation Assistant",
  ],
  ["Pharmacist", "Pharmacy Technician", "Pharmacy Assistant"],
  ["Dental Assistant", "Dental Hygienist", "Dental Receptionist", "Dentist"],
  [
    "Medical Office Assistant",
    "Medical Receptionist",
    "Unit Clerk",
    "Medical Administrative Assistant",
  ],
  [
    "Medical Laboratory Technologist",
    "Medical Laboratory Assistant",
    "Medical Radiation Technologist",
  ],
  [
    "Administrative Assistant",
    "Office Administrator",
    "Executive Assistant",
    "Receptionist",
    "Office Manager",
    "Data Entry Clerk",
  ],
  [
    "Human Resources Coordinator",
    "HR Generalist",
    "Recruiter",
    "Talent Acquisition Specialist",
    "Human Resources Manager",
  ],
  [
    "Sales Representative",
    "Account Executive",
    "Account Manager",
    "Business Development Representative",
    "Sales Manager",
  ],
  [
    "Retail Sales Associate",
    "Cashier",
    "Merchandiser",
    "Store Manager",
    "Retail Supervisor",
  ],
  [
    "Marketing Coordinator",
    "Marketing Manager",
    "Communications Specialist",
    "Social Media Manager",
    "Content Writer",
    "Copywriter",
  ],
  [
    "Graphic Designer",
    "Art Director",
    "Illustrator",
    "Video Editor",
    "Photographer",
  ],
  ["Legal Assistant", "Law Clerk", "Paralegal", "Lawyer"],
  [
    "Financial Advisor",
    "Bank Teller",
    "Mortgage Specialist",
    "Credit Analyst",
    "Insurance Advisor",
    "Claims Adjuster",
  ],
  [
    "Property Manager",
    "Leasing Agent",
    "Real Estate Agent",
    "Building Superintendent",
  ],
  [
    "Civil Engineer",
    "Civil Engineering Technologist",
    "Structural Engineer",
    "Surveyor",
    "Construction Estimator",
  ],
  [
    "Mechanical Engineer",
    "Mechanical Designer",
    "Mechanical Engineering Technologist",
    "CAD Technician",
  ],
  [
    "Electrical Engineer",
    "Controls Engineer",
    "Automation Engineer",
    "Electronics Technician",
  ],
  [
    "Carpenter",
    "Construction Labourer",
    "Framer",
    "Cabinetmaker",
    "Construction Supervisor",
    "Site Superintendent",
  ],
  [
    "Plumber",
    "Pipefitter",
    "Steamfitter",
    "HVAC Technician",
    "Refrigeration Mechanic",
  ],
  ["Welder", "Fabricator", "Machinist", "CNC Operator", "Tool and Die Maker"],
  [
    "Millwright",
    "Industrial Mechanic",
    "Maintenance Technician",
    "Heavy Equipment Mechanic",
    "Automotive Service Technician",
  ],
  [
    "Production Worker",
    "Assembler",
    "Machine Operator",
    "Quality Inspector",
    "Production Supervisor",
  ],
  ["Truck Driver", "Delivery Driver", "Bus Driver", "Courier", "Dispatcher"],
  [
    "Logistics Coordinator",
    "Supply Chain Analyst",
    "Inventory Coordinator",
    "Procurement Specialist",
    "Buyer",
    "Operations Manager",
  ],
  [
    "Restaurant Manager",
    "Server",
    "Bartender",
    "Barista",
    "Food Service Supervisor",
  ],
  [
    "Hotel Manager",
    "Front Desk Agent",
    "Housekeeper",
    "Concierge",
    "Guest Services Agent",
  ],
  [
    "Cleaner",
    "Custodian",
    "Janitor",
    "Facilities Coordinator",
    "Building Operator",
  ],
  [
    "Landscaper",
    "Groundskeeper",
    "Horticulturist",
    "Farm Worker",
    "Greenhouse Worker",
  ],
  ["Security Guard", "Loss Prevention Officer", "Security Supervisor"],
  [
    "Environmental Scientist",
    "Environmental Technician",
    "Biologist",
    "Research Assistant",
    "Laboratory Technician",
  ],
  [
    "Policy Analyst",
    "Program Coordinator",
    "Program Manager",
    "Community Outreach Coordinator",
    "Fundraising Coordinator",
  ],
  [
    "IT Support Specialist",
    "Help Desk Technician",
    "Systems Administrator",
    "Network Administrator",
    "Cybersecurity Analyst",
  ],
  [
    "Full-Stack Developer",
    "Backend Developer",
    "Frontend Developer",
    "Software Engineer",
    "API Developer",
  ],
  [
    "Backend Developer",
    "Platform Engineer",
    "Integration Engineer",
    "Cloud Engineer",
    "DevOps Engineer",
    "Site Reliability Engineer",
  ],
  [
    "Data Analyst",
    "Business Analyst",
    "Data Engineer",
    "Analytics Engineer",
    "Data Scientist",
  ],
  [
    "AI Application Developer",
    "Machine Learning Engineer",
    "Data Scientist",
    "Backend Developer",
  ],
  [
    "Frontend Developer",
    "UX Designer",
    "Product Designer",
    "UI Developer",
    "Mobile Developer",
  ],
  ["Product Manager", "Project Manager", "Business Analyst", "Product Owner"],
  ["QA Engineer", "Test Automation Engineer", "Software Engineer"],
];
// Show a cross-section on focus, then search every title as the user types.
export const roles = [
  ...new Set([
    "Full-Stack Developer",
    ...families.map((group) => group[0]),
    ...families.flat(),
  ]),
];
export const fold = (s: string) =>
  s
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/[^\p{L}\p{N}+#]/gu, "");
export const roleAliases = new Map(
  Object.entries({
    rn: "registerednurse",
    nurse: "registerednurse",
    rpn: "registeredpracticalnurse",
    lpn: "licensedpracticalnurse",
    psw: "personalsupportworker",
    ece: "earlychildhoodeducator",
    cpa: "accountant",
    hr: "hrgeneralist",
    csr: "customerservicerepresentative",
    softwaredeveloper: "softwareengineer",
    fullstackengineer: "fullstackdeveloper",
    frontendengineer: "frontenddeveloper",
    backendengineer: "backenddeveloper",
  }),
);
export function suggestions(targets: string[], chosen: string[]) {
  const exclude = new Set([...targets, ...chosen].map(fold));
  const candidates = targets.map((target) => {
    const title = fold(
      target.replace(
        /^(senior|junior|lead|staff|intermediate|entry[- ]level)\s+/i,
        "",
      ),
    );
    const key = roleAliases.get(title) ?? title;
    const exact = families.filter((group) =>
      group.some((r) => fold(r) === key),
    );
    const groups = exact.length
      ? exact
      : families.filter((group) =>
          group.some((r) => {
            const stem = fold(r).replace(/developer$|engineer$/, "");
            return stem.length >= 4 && key.includes(stem);
          }),
        );
    return [...new Set(groups.flat())].filter(
      (r) => !exclude.has(fold(r)) && fold(r) !== key,
    );
  });
  const result = new Set<string>();
  for (let i = 0; i < 6; i++)
    for (const list of candidates) {
      if (list[i]) result.add(list[i]);
      if (result.size === 6) return [...result];
    }
  return [...result];
}
