# Setup Checklist (Day 0, for you to do)

These steps need **your identity, login or payment**, so the coding agent can't do them for you. Each takes 5–15 minutes. Tick them off as you go.

## Already on your PC ✅
- Git 2.54 · Node.js 24 · Docker 29 · VS Code · winget
- Python 3.13 / 3.14 (through the `py` launcher). Your default `python` is **3.9, which is too old for Google ADK**. We will use `py -3.13` for this project.

## To do

### 1. Register and submit the idea (deadline 3 Dec 2026; shortlisting is rolling, so go early)
- [ ] Register at https://hack2skill.com/event/buildwithgemini/
- [ ] Paste the text from `docs/idea_submission.md` into the form (choose **PS01**)
- [ ] Fill in the Team section (your name, role, company)

### 2. Google Cloud account
- [ ] Go to https://console.cloud.google.com and sign in with your Google account
- [ ] Activate billing (new accounts usually get free trial credits; shortlisted teams also get $100 credits)
- [ ] Create a project named `rm-copilot` and **note the Project ID**
- [ ] Set a budget alert (Billing → Budgets & alerts → for example ₹2,000) so there are no surprises

### 3. Install the Google Cloud CLI (gcloud)
Run this in a terminal (or type `! winget install Google.CloudSDK` here in Claude Code):
```
winget install Google.CloudSDK
```
Then close and reopen the terminal and run:
```
gcloud auth login
gcloud auth application-default login
gcloud config set project YOUR_PROJECT_ID
```

### 4. Enable the Google Cloud APIs (the coding agent can run this once gcloud is logged in)
```
gcloud services enable aiplatform.googleapis.com run.googleapis.com discoveryengine.googleapis.com firestore.googleapis.com storage.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
```

### 5. GitHub
- [ ] Create a free account at https://github.com (if you don't have one)
- [ ] Later, the agent will create a public repo `rm-sahayak` and push the code

### 6. Social posts (10% of the score)
- [ ] Post #1 on LinkedIn: "Registered for #BuildwithGemini, building RM-Sahayak, a voice AI assistant for bank RMs". Tag Google Cloud, YourStory and Hack2skill.

## Secrets rule
Never paste API keys or passwords into chat, code or GitHub. They go only in `backend/.env`, which git ignores. Copy `.env.example` to create it.
