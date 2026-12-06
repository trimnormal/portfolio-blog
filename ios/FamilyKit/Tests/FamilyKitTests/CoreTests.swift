import Foundation
import Testing
@testable import FamilyKit

// MARK: PKCE + handoff

@Test func pkceMatchesRFC7636Example() {
    // RFC 7636 appendix B.
    let pkce = PKCE(verifier: "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
    #expect(pkce.challenge == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
}

@Test func randomVerifierIsServerAcceptable() {
    let pkce = PKCE.random()
    #expect(pkce.verifier.count == 43)
    #expect(pkce.challenge.count == 43)
    #expect(pkce.verifier.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" })
    #expect(PKCE.random().verifier != pkce.verifier)
}

@Test func loginURLCarriesChallenge() {
    let pkce = PKCE(verifier: "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
    #expect(pkce.loginURL().absoluteString
        == "https://zacharycorbishley.com/api/auth/native/login?challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
}

@Test func handoffParsing() {
    #expect(PKCE.handoff(from: URL(string: "familyapps://auth?handoff=abc.def")!) == "abc.def")
    #expect(PKCE.handoff(from: URL(string: "familyapps://auth?handoff=")!) == nil)
    #expect(PKCE.handoff(from: URL(string: "familyapps://other?handoff=x")!) == nil)
    #expect(PKCE.handoff(from: URL(string: "https://auth?handoff=x")!) == nil)
}

// MARK: Requests

@Test func requestsLookLikeTheBrowsers() throws {
    let api = APIClient(tokens: TokenBox("tok.mac"))
    let get = api.makeRequest("GET", "/api/kitchen/items")
    #expect(get.url?.absoluteString == "https://zacharycorbishley.com/api/kitchen/items")
    #expect(get.value(forHTTPHeaderField: "Cookie") == "__Host-session=tok.mac")
    #expect(get.value(forHTTPHeaderField: "Origin") == "https://zacharycorbishley.com")
    #expect(get.value(forHTTPHeaderField: "Content-Type") == nil)

    let put = api.makeRequest("PUT", "/api/shopping/items/123", body: Data("{}".utf8))
    #expect(put.httpMethod == "PUT")
    #expect(put.value(forHTTPHeaderField: "Content-Type") == "application/json")

    let anonymous = APIClient(tokens: TokenBox()).makeRequest("POST", "/api/auth/native/redeem", body: Data())
    #expect(anonymous.value(forHTTPHeaderField: "Cookie") == nil)
}

@Test func errorMessages() {
    #expect(APIClient.errorMessage(Data(#"{"error":"Name is required"}"#.utf8), status: 400) == "Name is required")
    #expect(APIClient.errorMessage(Data("<html>".utf8), status: 404) == "Not Found")
}

@Test func itemDraftEncodesBlankKeepAtLeast() throws {
    let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ItemDraft(name: "Rice"))) as! [String: Any]
    #expect(json["keepAtLeast"] as? String == "")
    let kept = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ItemDraft(name: "Rice", keepAtLeast: 2))) as! [String: Any]
    #expect(kept["keepAtLeast"] as? Double == 2)
}

@Test func newEntryOmitsMissingQuantity() throws {
    let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(NewEntry(name: "Milk"))) as! [String: Any]
    #expect(json["quantity"] == nil && json["itemId"] == nil)
}

// MARK: Models

@Test func decodesKitchenAndShopping() throws {
    let items = try JSONDecoder().decode(ItemList.self, from: Data(#"""
    {"items":[{"id":"a","name":"Rice","quantity":1,"unit":"kg","location":"pantry","expires":"","notes":"",
      "keepAtLeast":2,"updatedAt":"x","updatedBy":"Zach"},
     {"id":"b","name":"Salt","quantity":0.5,"location":"spices","keepAtLeast":""}]}
    """#.utf8)).items
    #expect(items[0].isLow && items[0].shortfall == 1)
    #expect(items[1].keepAtLeast.value == nil && items[1].unit == "" && !items[1].isLow)
    #expect(NewEntry.restock(items[0]).quantity == 1)

    let entries = try JSONDecoder().decode(EntryList.self, from: Data(#"""
    {"items":[{"id":"1","name":"Milk","quantity":"","unit":"","notes":"","checked":false},
              {"id":"2","name":"Eggs","quantity":12,"checked":true,"restocked":null},
              {"id":"3","name":"Rice","quantity":1,"checked":true,"restocked":{"id":"a","name":"Rice","quantity":2,"unit":"kg"}}]}
    """#.utf8)).items
    #expect(entries[0].quantity.value == nil && entries[0].restocked == nil)
    #expect(ShoppingModel.restockMessage(entries[0]) == "Milk checked off.")
    #expect(ShoppingModel.restockMessage(entries[1]).contains("nothing to restock"))
    #expect(ShoppingModel.restockMessage(entries[2]) == "Rice checked off; kitchen now has 2 kg Rice.")
}

@Test func remainingPercentAndRestockedNew() throws {
    let items = try JSONDecoder().decode(ItemList.self, from: Data(#"""
    {"items":[{"id":"a","name":"Cumin","quantity":1,"unit":"jar","location":"spices","remaining":20},
     {"id":"b","name":"Paprika","quantity":1,"unit":"jar","location":"spices","remaining":50},
     {"id":"c","name":"Oregano","quantity":2,"unit":"jar","location":"spices","remaining":10},
     {"id":"d","name":"Thyme","quantity":1,"location":"spices","remaining":""}]}
    """#.utf8)).items
    #expect(items[0].remaining.value == 20 && items[0].isLow)
    #expect(!items[1].isLow && !items[2].isLow)  // half full; a spare jar
    #expect(items[3].remaining.value == nil && !items[3].isLow)
    #expect(items[0].draft.remaining.value == 20)  // PUT sends it back, so saving keeps it

    let body = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ItemDraft(name: "Salt"))) as? [String: Any]
    #expect(body?["remaining"] as? String == "")

    let entry = try JSONDecoder().decode(ShoppingEntry.self, from: Data(#"""
    {"id":"1","name":"Apples","quantity":4,"unit":"apple","checked":true,"restockedNew":true,
     "restocked":{"id":"e","name":"Apples","quantity":4,"unit":"apple","location":"pantry"}}
    """#.utf8))
    #expect(ShoppingModel.restockMessage(entry) == "Apples checked off and added to the kitchen: 4 apple Apples in the pantry.")
}

@Test func needsSuggestionsSkipWhatsOnTheList() throws {
    let needs = try JSONDecoder().decode(Needs.self, from: Data(#"""
    {"out":[{"id":"a","name":"Milk","quantity":0,"onList":true}],
     "low":[{"id":"b","name":"Rice","quantity":1,"unit":"kg","keepAtLeast":3,"onList":false}],
     "expired":[],"expiringSoon":[{"id":"c","name":"Yogurt","quantity":1,"expires":"2026-12-07"}],"onList":[]}
    """#.utf8))
    #expect(needs.suggestions.map(\.detail) == ["low: 1 kg, keep 3 kg", "expiring soon (2026-12-07)"])
}

@Test func expiryLabels() {
    var cal = Calendar(identifier: .gregorian)
    cal.timeZone = TimeZone(identifier: "UTC")!
    let today = cal.date(from: DateComponents(year: 2026, month: 12, day: 6, hour: 15))!
    func item(_ d: String) -> KitchenItem { KitchenItem(id: "x", name: "x", expires: d) }
    #expect(item("").expiry(today: today, calendar: cal) == .none)
    #expect(item("2026-12-05").expiry(today: today, calendar: cal) == .expired)
    #expect(item("2026-12-06").expiry(today: today, calendar: cal).label == "today")
    #expect(item("2026-12-09").expiry(today: today, calendar: cal) == .soon(days: 3))
    #expect(item("2026-12-10").expiry(today: today, calendar: cal) == .fine)
}

@Test func amounts() {
    #expect(formatAmount(2) == "2")
    #expect(formatAmount(0.3333333) == "0.333")
    #expect(amountText(nil, "kg") == "kg")
    #expect(amountText(1.5, "") == "1.5")
}

// MARK: Multipart

@Test func multipartPutsFileLast() {
    let form = Multipart.s3Post(fields: ["key": "uploads/a.jpg", "Content-Type": "image/jpeg", "policy": "p"],
                                file: Data([0xFF, 0xD8]), filename: "photo.jpg", contentType: "image/jpeg", boundary: "B")
    let text = String(decoding: form.body, as: UTF8.self)
    #expect(form.contentType == "multipart/form-data; boundary=B")
    let file = text.range(of: "name=\"file\"")!.lowerBound
    for field in ["Content-Type", "key", "policy"] {
        #expect(text.range(of: "name=\"\(field)\"")!.lowerBound < file)
    }
    #expect(text.hasSuffix("\r\n--B--\r\n"))
}
