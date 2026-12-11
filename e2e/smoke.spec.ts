import { expect, test, type Page } from "@playwright/test"

/**
 * P6.20 — the Fig. 5 flow end to end against the full stack:
 * sign up → chat with a symptom sentence → see predictions → Book a recommended doctor →
 * confirm → appointment on the patient dashboard → log in as that doctor → appointment there.
 *
 * Needs the seeded demo doctor credentials in E2E_DOCTOR_EMAIL / E2E_DOCTOR_PASSWORD, and that
 * doctor must be among the recommended doctors for the sentence below (set E2E_DOCTOR_NAME to
 * pick them). Status: written, not yet run (the stack could not run where it was written).
 */

const SENTENCE = "I have had a fever, sore throat and a cough for two days"
const stamp = Date.now()
const patient = {
  name: `E2E Patient ${stamp}`,
  email: `e2e-patient-${stamp}@example.test`,
  password: `E2e-pass-${stamp}`,
}

async function pickFirstOpenSlot(page: Page) {
  const slots = page.getByTestId("slots").getByRole("button")
  const days = page.getByRole("listbox", { name: "Date" }).getByRole("option")
  const dayCount = await days.count()
  for (let i = 0; i < dayCount; i++) {
    if ((await slots.count()) > 0) break
    await days.nth(i).click()
    await page.waitForTimeout(500)
  }
  await expect(slots.first()).toBeVisible()
  await slots.first().click()
}

test("chat → predictions → book → patient and doctor dashboards", async ({ page, browser }) => {
  // 1. sign up (consent box is unticked by default and required)
  await page.goto("/signup")
  await page.getByLabel("Full Name").fill(patient.name)
  await page.getByLabel("Email").fill(patient.email)
  await page.getByLabel("Password").fill(patient.password)
  const consent = page.getByTestId("consent")
  await expect(consent).not.toBeChecked()
  await expect(page.getByRole("button", { name: "Sign Up" })).toBeDisabled()
  await consent.check()
  await page.getByRole("button", { name: "Sign Up" }).click()
  await page.waitForURL("**/dashboard")

  // 2. chat
  await page.goto("/ai-assistant")
  await expect(page.getByTestId("prototype-notice")).toBeVisible()
  await page.getByLabel("Describe your symptoms").fill(SENTENCE)
  await page.getByRole("button", { name: "Send" }).click()

  // 3. predictions + disclaimer + model label
  const card = page.getByTestId("result-card").last()
  await expect(card.getByTestId("predictions")).toBeVisible()
  await expect(card.getByText("Possible conditions — not a diagnosis")).toBeVisible()
  await expect(card.getByTestId("disclaimer")).toBeVisible()
  await expect(card.getByTestId("model-label")).toBeVisible()

  // 4. Book a recommended doctor
  const recommended = card.getByTestId("recommended")
  await expect(recommended).toBeVisible()
  const wanted = process.env.E2E_DOCTOR_NAME
  let bookLink = recommended.getByTestId("book-recommended").first()
  if (wanted) {
    bookLink = recommended.locator("div", { hasText: wanted }).getByTestId("book-recommended").first()
  }
  await bookLink.click()
  await page.waitForURL("**/doctor/**")
  const doctorName = (await page.getByRole("heading", { level: 1 }).textContent())?.trim() ?? ""

  // 5. confirm (the deep link may already have pre-selected the next slot)
  const confirm = page.getByTestId("confirm-booking")
  if (await confirm.isDisabled()) await pickFirstOpenSlot(page)
  await confirm.click()
  await expect(page.getByTestId("booking-success")).toBeVisible()

  // 6. patient dashboard
  await page.goto("/dashboard")
  await expect(page.getByTestId("upcoming-appointments").getByText(doctorName)).toBeVisible()

  // 7. doctor dashboard
  const email = process.env.E2E_DOCTOR_EMAIL
  const password = process.env.E2E_DOCTOR_PASSWORD
  test.skip(!email || !password, "E2E_DOCTOR_EMAIL / E2E_DOCTOR_PASSWORD not set")
  const ctx = await browser.newContext()
  const doc = await ctx.newPage()
  await doc.goto("/login")
  await doc.getByLabel("Email").fill(email!)
  await doc.getByLabel("Password").fill(password!)
  await doc.getByRole("button", { name: "Login" }).click()
  await doc.waitForURL("**/doctor-dashboard")
  await expect(
    doc.getByTestId("doctor-appointment").filter({ hasText: patient.name }).first(),
  ).toBeVisible()
  await ctx.close()
})

test("emergency input shows the banner and the disclaimer", async ({ page }) => {
  await page.goto("/ai-assistant")
  await page.getByLabel("Describe your symptoms").fill("I have crushing chest pain and I can't breathe")
  await page.getByRole("button", { name: "Send" }).click()
  const card = page.getByTestId("result-card").last()
  await expect(card.getByTestId("emergency-banner")).toBeVisible()
  await expect(card.getByText(/112/).first()).toBeVisible()
  await expect(card.getByTestId("disclaimer")).toBeVisible()
})
