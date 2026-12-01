import Foundation
import SwiftUI
import AVFoundation
import MediaPlayer
import Combine
import CryptoKit
import UIKit

@MainActor final class MusicModel:ObservableObject {
    let audio=Audio()
    @Published var local:[Song]=[]
    @Published var remote:[Song]=[]
    @Published var playlists:[Playlist]=[]
    @Published var current:Song?
    @Published var cover:UIImage?
    @Published var palette:[Color]=[Color(hex:0x241d2c),Color(hex:0x211c28),Color(hex:0x17141d),Color(hex:0x17141d)]
    @Published var expanded=true
    @Published var online=true
    @Published var autoColor=true
    @Published var gradient=true
    @Published var outline=true
    @Published var shuffle=false
    @Published var repeatOne=false
    @Published var address=UserDefaults.standard.string(forKey:"bridgeAddress") ?? ""
    @Published var key=KeyStore.get()
    @Published var query=""
    @Published var message=""
    @Published var busy=false
    @Published var result:Catalog?
    @Published var detail:Catalog?
    @Published var detailName=""
    @Published var selectedPlaylist:Int?=nil
    @Published var tab="home"
    @Published var downloadedOnly=false
    @Published var usbConnected=false
    @Published var usbHost=""
    @Published var usbNotice=""
    @Published var usbImported=0
    @Published var sleepMinutes=0
    private var usbScanning=false
    private var lastUSBHeartbeat:USBHeartbeat?
    private var sleepTask:Task<Void,Never>?
    private var documents:URL { fm.urls(for:.documentDirectory,in:.userDomainMask)[0] }
    private static let usbExtensions:Set<String>=["mp3","m4a","aac","wav","aiff","aif","caf","flac","alac","mp4"]
    struct USBHeartbeat:Decodable {let protocolVersion:Int;let host:String;let timestamp:Double}
    struct USBTransfer:Decodable {let protocolVersion:Int;let id:String;let name:String;let bytes:Int64;let sha256:String}
    func setSleep(_ minutes:Int){
        sleepTask?.cancel();sleepMinutes=minutes
        guard minutes>0 else{return}
        sleepTask=Task{[weak self] in
            do{try await Task.sleep(nanoseconds:UInt64(minutes)*60_000_000_000)}catch{return}
            guard let self,!Task.isCancelled else{return};self.audio.pause();self.sleepMinutes=0
        }
    }
    func usbLoop() async {
        while !Task.isCancelled {await scanUSB();do{try await Task.sleep(nanoseconds:2_000_000_000)}catch{return}}
    }
    func scanUSB() async {
        guard !usbScanning else{return};usbScanning=true;defer{usbScanning=false}
        let heartbeat=documents.appendingPathComponent("ssn-usb-status.json")
        if let size=(try? heartbeat.resourceValues(forKeys:[.fileSizeKey]))?.fileSize,size<8192,let data=try? Data(contentsOf:heartbeat),let h=try? JSONDecoder().decode(USBHeartbeat.self,from:data),h.protocolVersion==1{lastUSBHeartbeat=h}
        let h=lastUSBHeartbeat
        let age=h.map{Date().timeIntervalSince1970-$0.timestamp} ?? 999
        let connected=h?.protocolVersion==1 && age >= -20 && age < 45
        if connected != usbConnected {usbConnected=connected;usbHost=connected ? String((h?.host ?? "ПК").prefix(80)):"";usbNotice=connected ? "Подключено к ПК по USB":"USB отключён";UINotificationFeedbackGenerator().notificationOccurred(connected ? .success:.warning)}
        let entries=(try? fm.contentsOfDirectory(at:documents,includingPropertiesForKeys:[.isRegularFileKey,.fileSizeKey],options:[.skipsHiddenFiles])) ?? []
        for manifest in entries where manifest.lastPathComponent.hasPrefix("ssn-usb-") && manifest.pathExtension=="json" && manifest != heartbeat {
            guard !Task.isCancelled else{return}
            guard let info=try? manifest.resourceValues(forKeys:[.isRegularFileKey,.fileSizeKey]),info.isRegularFile==true,(info.fileSize ?? 0)<8192,let data=try? Data(contentsOf:manifest),let m=try? JSONDecoder().decode(USBTransfer.self,from:data),m.protocolVersion==1,let id=UUID(uuidString:m.id),manifest.lastPathComponent=="ssn-usb-\(m.id).json",m.bytes>0,m.bytes<=1_073_741_824,m.sha256.range(of:"^[a-f0-9]{64}$",options:.regularExpression) != nil else{continue}
            let ext=(m.name as NSString).pathExtension.lowercased();guard Self.usbExtensions.contains(ext) else{continue}
            let payload=documents.appendingPathComponent("ssn-usb-\(m.id).\(ext)")
            let target="usb-\(id.uuidString.lowercased()).\(ext)"
            if local.contains(where:{$0.localName==target}){try? fm.removeItem(at:manifest);try? fm.removeItem(at:payload);continue}
            guard let r=try? payload.resourceValues(forKeys:[.isRegularFileKey,.fileSizeKey]),r.isRegularFile==true,Int64(r.fileSize ?? -1)==m.bytes else{continue}
            let valid=await Task.detached(priority:.utility){Self.verifyUSB(payload,expected:m.sha256)}.value
            guard valid,!Task.isCancelled else{continue}
            if await importOne(payload,name:target,displayName:(m.name as NSString).lastPathComponent){usbImported+=1;usbNotice="USB: добавлено треков — \(usbImported)";try? fm.removeItem(at:manifest);try? fm.removeItem(at:payload)}
        }
    }
    nonisolated private static func verifyUSB(_ url:URL,expected:String)->Bool{
        guard let file=try? FileHandle(forReadingFrom:url) else{return false};defer{try? file.close()};var h=SHA256()
        do{while let data=try file.read(upToCount:256*1024),!data.isEmpty{h.update(data:data)};return h.finalize().map{String(format:"%02x",$0)}.joined()==expected}catch{return false}
    }

    private var queue:[Song]=[], index=0, coverTask:Task<Void,Never>?, remoteCommands:[Any]=[], subs=Set<AnyCancellable>()
    private let fm=FileManager.default
    private var dir:URL { fm.urls(for:.documentDirectory,in:.userDomainMask)[0].appendingPathComponent("SSN.music",isDirectory:true) }
    private var db:URL {dir.appendingPathComponent("library.json")}
    var bridge:Bridge? {try? Bridge(address:address,key:key)}
    var songs:[Song]{local+remote}
    var currentFavorite:Bool { guard let current else{return false};return songs.first(where:{$0.id==current.id})?.favorite ?? current.favorite }
    var visible:[Song]{
        var a=songs
        if let selectedPlaylist,let p=playlists.first(where:{$0.id==selectedPlaylist}){a=p.tracks.compactMap{ id in remote.first(where:{$0.serverID==id}) }}
        else if tab=="home" || tab=="fav"{a=a.filter(\.favorite)}
        if downloadedOnly && (tab=="all" || tab=="fav"){a=a.filter{$0.localName != nil}}
        let q=query.trimmingCharacters(in:.whitespacesAndNewlines)
        if !online && !q.isEmpty{a=a.filter{($0.title+" "+$0.artist+" "+$0.album).localizedCaseInsensitiveContains(q)}}
        return a
    }
    init(){try? fm.createDirectory(at:dir,withIntermediateDirectories:true);if let d=try? Data(contentsOf:db),let x=try? JSONDecoder().decode([Song].self,from:d){local=x}
        let u=UserDefaults.standard;autoColor=u.object(forKey:"autoColor") as? Bool ?? true;gradient=u.object(forKey:"gradient") as? Bool ?? true;outline=u.object(forKey:"outline") as? Bool ?? true
        let g=u.array(forKey:"gains") as? [Double] ?? [];audio.gains=g.count==10 ? g : Array(repeating:0,count:10);audio.volume=u.object(forKey:"volume") as? Double ?? 0.75;audio.rate=min(2,max(0.5,u.object(forKey:"rate") as? Double ?? 1));audio.semitones=min(6,max(-6,u.object(forKey:"semitones") as? Double ?? 0))
        audio.onEnd={[weak self] in self?.next(automatic:true)}
        audio.$position.combineLatest(audio.$playing).throttle(for:.seconds(1),scheduler:RunLoop.main,latest:true).sink{[weak self] _ in self?.nowPlaying()}.store(in:&subs)
        let cc=MPRemoteCommandCenter.shared()
        remoteCommands.append(cc.playCommand.addTarget{[weak self] _ in Task{@MainActor in self?.audio.resume()};return .success})
        remoteCommands.append(cc.pauseCommand.addTarget{[weak self] _ in Task{@MainActor in self?.audio.pause()};return .success})
        remoteCommands.append(cc.togglePlayPauseCommand.addTarget{[weak self] _ in Task{@MainActor in self?.audio.toggle()};return .success})
        remoteCommands.append(cc.nextTrackCommand.addTarget{[weak self] _ in Task{@MainActor in self?.next()};return .success})
        remoteCommands.append(cc.previousTrackCommand.addTarget{[weak self] _ in Task{@MainActor in self?.previous()};return .success})
        remoteCommands.append(cc.changePlaybackPositionCommand.addTarget{[weak self] event in guard let e=event as? MPChangePlaybackPositionCommandEvent else{return .commandFailed};Task{@MainActor in self?.audio.seek(e.positionTime)};return .success})
    }
    func settings(){let u=UserDefaults.standard;u.set(autoColor,forKey:"autoColor");u.set(gradient,forKey:"gradient");u.set(outline,forKey:"outline");u.set(audio.gains,forKey:"gains");u.set(audio.volume,forKey:"volume");u.set(audio.rate,forKey:"rate");u.set(audio.semitones,forKey:"semitones");applyPalette()}
    func saveBridge() async {do{_ = try Bridge(address:address,key:key);try KeyStore.save(key);UserDefaults.standard.set(address,forKey:"bridgeAddress");await refresh()}catch{message=error.localizedDescription}}
    func refresh() async {guard let bridge else{return};do{let state:ServerState=try await bridge.request("/api/state");remote=state.tracks.map(\.song);playlists=state.playlists;message=""}catch{message=error.localizedDescription}}
    func restore() async {guard let bridge else{return};do{let _:EmptyReply=try await bridge.request("/api/action/restore_sources",body:[:]);await refresh()}catch{message=error.localizedDescription}}
    func importPlaylist(_ url:String) async {guard let bridge else{message="Сначала подключи медиатеку ПК";return};busy=true;defer{busy=false};do{let _:EmptyReply=try await bridge.request("/api/action/import_url",body:["url":url]);await refresh()}catch{message=error.localizedDescription}}
    func search() async {guard online else{result=nil;detail=nil;return};guard let bridge else{message="Подключи музыкальный шлюз в меню «Источники»";return};let q=query.trimmingCharacters(in:.whitespacesAndNewlines);guard !q.isEmpty else{result=nil;detail=nil;return};busy=true;defer{busy=false};do{let r:Catalog=try await bridge.request("/api/action/catalog_search",body:["query":q]);if query.trimmingCharacters(in:.whitespacesAndNewlines)==q{result=r;detail=nil;message=r.warnings.joined(separator:" · ")}}catch{message=error.localizedDescription}}
    func openGroup(_ g:CatalogGroup,kind:String) async {guard let bridge else{return};busy=true;defer{busy=false};do{detail=try await bridge.request("/api/action/catalog_detail",body:["source":g.source,"kind":kind,"remote_id":g.id]);detailName=g.title;groupContext=["source":g.source,"kind":kind,"remote_id":g.id]}catch{message=error.localizedDescription}}
    private var groupContext:[String:Any]=[:]
    func onlineSong(_ t:CatalogSong,heart:Bool) async {guard let bridge,t.playable else{return};do{let context:[String:Any]=detail == nil ? ["query":query.trimmingCharacters(in:.whitespacesAndNewlines)] : groupContext;let added:Added=try await bridge.request("/api/action/catalog_add",body:["source":t.source,"remote_id":t.id,"context":context,"collect":heart]);await refresh();if !heart,let song=remote.first(where:{$0.serverID==added.id}){play(song,from:[song])}}catch{message=error.localizedDescription}}
    func importFiles(_ urls:[URL]) async {
        var count=0
        for url in urls {let ok=url.startAccessingSecurityScopedResource();defer{if ok{url.stopAccessingSecurityScopedResource()}};let ext=url.pathExtension.lowercased();guard Self.usbExtensions.contains(ext) else{continue};if await importOne(url,name:UUID().uuidString+"."+ext,displayName:url.lastPathComponent){count+=1}}
        message="Добавлено треков: \(count)"
    }
    private func importOne(_ url:URL,name:String,displayName:String) async -> Bool {
        let dest=dir.appendingPathComponent(name)
        do {
            // A retry after interruption may have left an orphan, but never overwrite an indexed track.
            if local.contains(where:{$0.localName==name}){return true}
            if fm.fileExists(atPath:dest.path){try fm.removeItem(at:dest)}
            try await Task.detached(priority:.utility){try FileManager.default.copyItem(at:url,to:dest)}.value
            do{_ = try AVAudioFile(forReading:dest)}catch{try? fm.removeItem(at:dest);throw error}
            let asset=AVURLAsset(url:dest);let metadata=(try? await asset.load(.commonMetadata)) ?? []
            var title=(displayName as NSString).deletingPathExtension,artist="",art:String?=nil
            for m in metadata{if m.commonKey == .commonKeyTitle,let v=try? await m.load(.stringValue){title=v};if m.commonKey == .commonKeyArtist,let v=try? await m.load(.stringValue){artist=v};if m.commonKey == .commonKeyArtwork,let d=try? await m.load(.dataValue),let image=UIImage(data:d),let jpeg=image.jpegData(compressionQuality:0.82){let a=name+".jpg";try? jpeg.write(to:dir.appendingPathComponent(a),options:.atomic);art=a}}
            let song=Song(id:"phone:"+name,title:title,artist:artist,favorite:true,localName:name,artwork:art)
            var updated=local;updated.append(song)
            try JSONEncoder().encode(updated).write(to:db,options:.atomic);local=updated;return true
        }catch{message="Не удалось импортировать \(displayName)";try? fm.removeItem(at:dest);try? fm.removeItem(at:dir.appendingPathComponent(name+".jpg"));return false}
    }
    private func persistLocal(){do{try JSONEncoder().encode(local).write(to:db,options:.atomic)}catch{message="Не удалось сохранить медиатеку"}}
    func heart(_ song:Song) async {if let i=local.firstIndex(where:{$0.id==song.id}){local[i].favorite.toggle();persistLocal();return};guard let bridge,let id=song.serverID else{return};do{let _:EmptyReply=try await bridge.request("/api/action/favorite",body:["id":id,"value":!(remote.first(where:{$0.id==song.id})?.favorite ?? song.favorite)]);await refresh()}catch{message=error.localizedDescription}}
    func artURL(_ s:Song)->URL?{if s.localName != nil,let art=s.artwork{return dir.appendingPathComponent(art)};return bridge?.artwork(s.artwork)}
    func play(_ song:Song,from list:[Song]){guard song.available else{message="Трек недоступен";return};let url:URL?=song.localName.map{dir.appendingPathComponent($0)} ?? song.serverID.flatMap{bridge?.url("/audio/\($0)")};guard let url else{message="Подключи источник";return};queue=list.filter(\.available);if !queue.contains(where:{$0.id==song.id}){queue.append(song)};index=queue.firstIndex(where:{$0.id==song.id}) ?? 0;let first=current==nil;current=song;if first{withAnimation(.easeInOut(duration:0.32)){expanded=true}};audio.load(url,local:song.localName != nil);loadCover(song);nowPlaying()}
    func next(automatic:Bool=false){guard !queue.isEmpty else{return};if automatic && repeatOne,let current{play(current,from:queue);return};if shuffle && queue.count>1{index=Int.random(in:1..<queue.count)+index;index%=queue.count}else{index=(index+1)%queue.count};play(queue[index],from:queue)}
    func previous(){if audio.position>3{audio.seek(0);return};guard !queue.isEmpty else{return};index=(index+queue.count-1)%queue.count;play(queue[index],from:queue)}
    private func loadCover(_ s:Song){coverTask?.cancel();let url=artURL(s);coverTask=Task{[weak self] in guard let self else{return};var image:UIImage?;if let url{if url.isFileURL{image=UIImage(contentsOfFile:url.path)}else if let (d,_)=try? await URLSession.shared.data(from:url){image=UIImage(data:d)}};guard !Task.isCancelled,self.current?.id==s.id else{return};withAnimation(.easeInOut(duration:0.85)){self.cover=image};self.applyPalette();self.nowPlaying()}}
    func applyPalette(){let defaultColors=[Color(hex:0x241d2c),Color(hex:0x211c28),Color(hex:0x17141d),Color(hex:0x17141d)];guard autoColor,let img=cover else{withAnimation(.easeInOut(duration:2.5)){palette=defaultColors};return};let renderer=UIGraphicsImageRenderer(size:CGSize(width:2,height:2),format:{let f=UIGraphicsImageRendererFormat();f.scale=1;return f}());let small=renderer.image{_ in img.draw(in:CGRect(x:0,y:0,width:2,height:2))};guard let cg=small.cgImage else{return};var pixels=[UInt8](repeating:0,count:16);let ok=pixels.withUnsafeMutableBytes{raw->Bool in guard let ctx=CGContext(data:raw.baseAddress,width:2,height:2,bitsPerComponent:8,bytesPerRow:8,space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue) else{return false};ctx.draw(cg,in:CGRect(x:0,y:0,width:2,height:2));return true};guard ok else{return};let colors=(0..<4).map{i in Color(red:0.055+Double(pixels[i*4])/255*0.24,green:0.05+Double(pixels[i*4+1])/255*0.24,blue:0.065+Double(pixels[i*4+2])/255*0.24)};withAnimation(.easeInOut(duration:2.5)){palette=colors}}
    private func nowPlaying(){guard let c=current else{return};var d:[String:Any]=[MPMediaItemPropertyTitle:c.title,MPMediaItemPropertyArtist:c.artist,MPMediaItemPropertyPlaybackDuration:audio.duration,MPNowPlayingInfoPropertyElapsedPlaybackTime:audio.position,MPNowPlayingInfoPropertyPlaybackRate:audio.playing ? audio.rate : 0];if let cover{d[MPMediaItemPropertyArtwork]=MPMediaItemArtwork(boundsSize:cover.size){_ in cover}};MPNowPlayingInfoCenter.default().nowPlayingInfo=d}
}
extension Color { init(hex:UInt32){self.init(red:Double((hex>>16)&255)/255,green:Double((hex>>8)&255)/255,blue:Double(hex&255)/255)} }
