import Foundation
import Security
import UIKit

struct Song: Codable, Identifiable, Hashable {
    var id: String
    var title: String
    var artist: String
    var album: String = ""
    var favorite: Bool = false
    var available: Bool = true
    var source: String = "local"
    var localName: String? = nil
    var artwork: String? = nil
    var serverID: Int? = nil
    var remoteID: String? = nil
}
struct RemoteSong: Decodable {
    let id: Int; let title: String; let artist: String; let album: String?; let favorite: Int?; let available: Bool; let source: String; let artwork: String?; let remote_id: String?; let blocked: Int?
    var song: Song { Song(id: "pc:\(id)", title: title, artist: artist, album: album ?? "", favorite: favorite == 1, available: available && blocked != 1, source: source, artwork: artwork, serverID: id, remoteID: remote_id) }
}
struct Playlist: Decodable, Identifiable { let id: Int; let name: String; let tracks: [Int] }
struct ServerState: Decodable { let tracks: [RemoteSong]; let playlists: [Playlist]; let sources: [String:Bool] }
struct CatalogSong: Decodable, Identifiable {
    let source: String; let id: String; let title: String; let artist: String; let album: String?; let artwork: String?; let playable: Bool
    var key: String { source + ":" + id }
}
struct CatalogGroup: Decodable, Identifiable { let source: String; let id: String; let title: String; let artist: String?; let artwork: String?; var key:String { source+":"+id } }
struct Catalog: Decodable { let tracks: [CatalogSong]; let albums: [CatalogGroup]; let artists: [CatalogGroup]; let warnings: [String] }
struct Added: Decodable { let id: Int }
struct EmptyReply: Decodable {}
struct BridgeError: LocalizedError { let text: String; var errorDescription: String? { text } }
struct Bridge {
    let base: URL; let key: String
    init(address: String, key: String) throws {
        guard let u = URL(string: address.trimmingCharacters(in: .whitespacesAndNewlines)), u.scheme == "https", let host = u.host, !host.isEmpty, u.user == nil, u.password == nil, u.query == nil, u.fragment == nil, u.path.isEmpty || u.path == "/", key.range(of: "^[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil else { throw BridgeError(text: "Введи HTTPS-адрес приватного шлюза и ключ подключения.") }
        self.base=u; self.key=key
    }
    func url(_ route: String) -> URL? { URL(string: base.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/" + key + route) }
    func artwork(_ raw: String?) -> URL? {
        guard let raw, !raw.isEmpty else { return nil }
        if raw.hasPrefix("/art/") { return url(raw) }
        guard let u=URL(string:raw), u.scheme == "https", let h=u.host, h == "yandex.net" || h.hasSuffix(".yandex.net") || h == "yandex.ru" || h.hasSuffix(".yandex.ru") else { return nil }; return u
    }
    func request<T:Decodable>(_ route:String, body:[String:Any]?=nil) async throws -> T {
        guard let u=url(route) else { throw BridgeError(text:"Неверный адрес шлюза") }
        var r=URLRequest(url:u); r.timeoutInterval=40; r.cachePolicy = .reloadIgnoringLocalCacheData
        if let body { r.httpMethod="POST"; r.httpBody=try JSONSerialization.data(withJSONObject:body); r.setValue("application/json",forHTTPHeaderField:"Content-Type") }
        let (data,response)=try await URLSession.shared.data(for:r)
        guard let http=response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else { throw BridgeError(text:"Шлюз не ответил или источник недоступен. Проверь подключение.") }
        return try JSONDecoder().decode(T.self,from:data)
    }
}
enum KeyStore {
    static let service="SSN.music.Mobile"
    static func get() -> String { let q:[String:Any]=[kSecClass as String:kSecClassGenericPassword,kSecAttrService as String:service,kSecAttrAccount as String:"bridge",kSecReturnData as String:true,kSecMatchLimit as String:kSecMatchLimitOne]; var result:CFTypeRef?; guard SecItemCopyMatching(q as CFDictionary,&result)==errSecSuccess,let d=result as? Data else{return ""};return String(data:d,encoding:.utf8) ?? "" }
    static func save(_ value:String) throws { let q:[String:Any]=[kSecClass as String:kSecClassGenericPassword,kSecAttrService as String:service,kSecAttrAccount as String:"bridge"]; let data=Data(value.utf8); var status=SecItemUpdate(q as CFDictionary,[kSecValueData as String:data] as CFDictionary); if status==errSecItemNotFound { var add=q;add[kSecValueData as String]=data;add[kSecAttrAccessible as String]=kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly;status=SecItemAdd(add as CFDictionary,nil) }; guard status==errSecSuccess else{throw BridgeError(text:"Не удалось сохранить ключ в Keychain")} }
}
