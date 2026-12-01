import SwiftUI
import UniformTypeIdentifiers
import UIKit

private let ink=Color(hex:0xf4f0fa), muted=Color(hex:0xa19aaa), accent=Color(hex:0xbc9aff), panel=Color(hex:0x1e1b23)

@MainActor struct ContentView: View {
    @StateObject private var model=MusicModel()
    @State private var menu=false
    @State private var sheet:MenuSheet?
    @State private var importing=false
    @State private var category="tracks"
    enum MenuSheet:String,Identifiable {case sources,playlists,eq,importList,connect,sleep;var id:String{rawValue}}
    var body: some View {
        ZStack(alignment:.topTrailing){
            GeometryReader{geo in
                ZStack{Color(hex:0x111014);if model.gradient{LinearGradient(colors:[model.palette[0],model.palette[1],model.palette[2],Color(hex:0x111014)],startPoint:.topLeading,endPoint:.bottomTrailing)}else{model.palette[0]};Color.black.opacity(0.10)}.ignoresSafeArea()
            }
            VStack(spacing:0){
                ScrollView {LazyVStack(alignment:.leading,spacing:22){
                    header
                    if model.usbConnected || !model.usbNotice.isEmpty {usbBar}
                    searchBar
                    if model.expanded,model.current != nil,model.tab=="home",model.selectedPlaylist==nil {NowPanel(model:model,audio:model.audio,onEQ:{sheet = .eq})}
                    else if model.current == nil && model.tab=="home"{welcome}
                    if model.tab=="all" || model.tab=="fav" {Toggle("Только на iPhone",isOn:$model.downloadedOnly).font(.subheadline).tint(accent)}
                    if model.online,let r=model.detail ?? model.result,!model.query.isEmpty{catalog(r)}
                    libraryHeader
                    if !model.message.isEmpty{Text(model.message).font(.footnote).foregroundStyle(muted).padding(.vertical,4)}
                    if model.visible.isEmpty{Text("Пока нет треков. Добавь музыку или найди её в поиске.").font(.subheadline).foregroundStyle(muted).padding(.vertical,22)}
                    ForEach(model.visible){s in SongRow(song:s,url:model.artURL(s),play:{model.play(s,from:model.visible)},heart:{Task{await model.heart(s)}})}
                }.padding(.horizontal,16).padding(.top,8).padding(.bottom,14).frame(maxWidth:560)}.scrollDismissesKeyboard(.interactively)
                if let song=model.current,(!model.expanded || model.tab != "home" || model.selectedPlaylist != nil) {CompactPlayer(model:model,audio:model.audio,song:song,onEQ:{sheet = .eq})}
                navigation
            }
            if menu{Color.black.opacity(0.001).ignoresSafeArea().onTapGesture{withAnimation(.spring(response:0.38,dampingFraction:0.82)){menu=false}};radialMenu}
        }.foregroundStyle(ink).preferredColorScheme(.dark)
        .task{await model.refresh()}
        .task{await model.usbLoop()}
        .sheet(item:$sheet){s in NavigationStack{switch s{case .sources:SourcesSheet(model:model);case .playlists:PlaylistSheet(model:model);case .eq:EQSheet(model:model,audio:model.audio);case .importList:ImportSheet(model:model);case .connect:USBConnectSheet(model:model);case .sleep:SleepSheet(model:model)} }.presentationDetents([.medium,.large]).presentationDragIndicator(.visible).preferredColorScheme(.dark)}
        .fileImporter(isPresented:$importing,allowedContentTypes:[.audio],allowsMultipleSelection:true){result in switch result{case .success(let urls):Task{await model.importFiles(urls)};case .failure(let e):model.message=e.localizedDescription}}
    }
    private var header:some View {
        HStack(spacing:8){AnimatedLogo().frame(width:42,height:42);VStack(alignment:.leading,spacing:1){Text("SN.music").font(.system(size:24,weight:.heavy)).lineLimit(1).minimumScaleFactor(0.7);Text("MOBILE · 0.2.0").font(.system(size:9,weight:.semibold)).tracking(1).foregroundStyle(muted)};Spacer();Button{importing=true}label:{Image(systemName:"plus").font(.system(size:19,weight:.medium)).frame(width:40,height:40).background(panel,in:RoundedRectangle(cornerRadius:12))}.accessibilityLabel("Добавить музыку");Button{withAnimation(.spring(response:0.38,dampingFraction:0.82)){menu.toggle()}}label:{Image(systemName:"ellipsis").font(.system(size:19,weight:.semibold)).frame(width:44,height:44).background(panel,in:Circle()).foregroundStyle(ink)}.accessibilityLabel("Меню")}
    }
    private var usbBar:some View {
        Button{sheet = .connect}label:{HStack(spacing:9){Image(systemName:"cable.connector").foregroundStyle(model.usbConnected ? Color.green:muted);VStack(alignment:.leading,spacing:2){Text(model.usbConnected ? "USB · Подключено":"SSN Connect").font(.caption.weight(.semibold));Text(model.usbNotice).font(.caption2).foregroundStyle(muted).lineLimit(2)};Spacer();Image(systemName:"chevron.right").font(.caption).foregroundStyle(muted)}.padding(10).background(panel,in:RoundedRectangle(cornerRadius:12))}.buttonStyle(.plain)
    }
    private var searchBar:some View {
        HStack(spacing:10){Image(systemName:"magnifyingglass").foregroundStyle(muted);TextField("Найти музыку",text:$model.query).submitLabel(.search).onSubmit{Task{await model.search()}}.onChange(of:model.query){v in if v.isEmpty{model.result=nil;model.detail=nil}};Divider().frame(height:22);Text(model.online ? "Онлайн":"Локально").font(.caption).foregroundStyle(muted);Toggle("Поиск онлайн",isOn:$model.online).labelsHidden().tint(accent).scaleEffect(0.78).frame(width:43).onChange(of:model.online){_ in model.result=nil;model.detail=nil;if model.online && !model.query.isEmpty{Task{await model.search()}}}}
            .padding(11).background(panel,in:RoundedRectangle(cornerRadius:12))
    }
    private var welcome:some View {
        ZStack(alignment:.leading){RoundedRectangle(cornerRadius:20).fill(LinearGradient(colors:[Color(hex:0x30213e),Color(hex:0x1b1821)],startPoint:.topLeading,endPoint:.bottomTrailing));HStack{VStack(alignment:.leading,spacing:10){Text("ТВОЯ МУЗЫКА. ТВОИ ПРАВИЛА.").font(.system(size:9,weight:.semibold)).tracking(1.2).foregroundStyle(accent);Text("Звук вне\nграниц.").font(.system(size:32,weight:.heavy)).minimumScaleFactor(0.7);Text("Личная коллекция, всегда под рукой.").font(.caption).foregroundStyle(muted)};Spacer();ZStack{ForEach([66.0,82.0,98.0],id:\.self){d in Circle().strokeBorder(accent.opacity(0.12),lineWidth:1).frame(width:d,height:d)};Text("S").font(.system(size:39,weight:.black)).foregroundStyle(Color(hex:0x17111f)).frame(width:62,height:62).background(accent.opacity(0.9),in:Circle())}}.padding(20)}.frame(minHeight:200)
    }
    private var libraryHeader: some View {
        VStack(alignment:.leading,spacing:4){Text("КОЛЛЕКЦИЯ").font(.system(size:10,weight:.semibold)).tracking(2.5).foregroundStyle(muted);HStack{Text(model.selectedPlaylist.flatMap{p in model.playlists.first(where:{$0.id==p})?.name} ?? (model.tab=="home" ? "Мне нравится":model.tab=="fav" ? "Мне нравится":"Все треки")).font(.system(size:25,weight:.bold));Spacer();Text("\(model.visible.count)").font(.caption).foregroundStyle(muted)}}
    }
    @ViewBuilder private func catalog(_ r:Catalog)->some View {
        VStack(alignment:.leading,spacing:12){HStack{Text(model.detail == nil ? "Результаты поиска":model.detailName).font(.title3.bold());Spacer();if model.busy{ProgressView().tint(accent)};if model.detail != nil{Button("Назад"){model.detail=nil}.font(.caption)}}
            if model.detail == nil{Picker("Категория",selection:$category){Text("Треки").tag("tracks");Text("Альбомы").tag("albums");Text("Исполнители").tag("artists")}.pickerStyle(.segmented)}
            if category=="tracks" || model.detail != nil{ForEach(r.tracks,id:\.key){t in let saved=model.remote.first{$0.remoteID==t.id && $0.source==t.source};SongRow(song:Song(id:t.key,title:t.title,artist:t.artist,album:t.album ?? "",favorite:saved?.favorite ?? false,available:t.playable,source:t.source,artwork:t.artwork),url:model.bridge?.artwork(t.artwork),play:{Task{await model.onlineSong(t,heart:false)}},heart:{Task{if let saved{await model.heart(saved)}else{await model.onlineSong(t,heart:true)}}})}}
            else {ForEach(category=="albums" ? r.albums:r.artists,id:\.key){g in Button{Task{await model.openGroup(g,kind:category=="albums" ? "album":"artist")}}label:{HStack{ArtworkView(url:model.bridge?.artwork(g.artwork),size:43);VStack(alignment:.leading){Text(g.title).font(.subheadline.weight(.semibold));Text(g.artist ?? "").font(.caption).foregroundStyle(muted)};Spacer();Image(systemName:"chevron.right").foregroundStyle(muted)}}.buttonStyle(.plain)}}
        }
    }
    private var navigation:some View {HStack{nav("home","house","Главная");nav("all","music.note.list","Все треки");nav("fav","heart","Избранное");Button{sheet = .playlists}label:{VStack(spacing:5){Image(systemName:"folder").font(.system(size:19));Text("Плейлисты").font(.system(size:10))}.frame(maxWidth:.infinity)}.foregroundStyle(muted)}.padding(.vertical,12).background(Color(hex:0x16141a))}
    private func nav(_ tab:String,_ icon:String,_ text:String)->some View{Button{model.selectedPlaylist=nil;model.tab=tab}label:{VStack(spacing:5){Image(systemName:icon).font(.system(size:19));Text(text).font(.system(size:10))}.frame(maxWidth:.infinity)}.foregroundStyle(model.tab==tab && model.selectedPlaylist==nil ? accent:muted)}
    private var radialMenu:some View {VStack(alignment:.trailing,spacing:13){Button{withAnimation(.spring(response:0.38,dampingFraction:0.82)){menu=false}}label:{Image(systemName:"xmark").frame(width:42,height:42).foregroundStyle(Color(hex:0x17111f)).background(accent,in:Circle())};ForEach(Array([("Источники","network",MenuSheet.sources),("Настройки звука","slider.horizontal.3",.eq),("Импорт плейлиста","square.and.arrow.down",.importList),("Плейлисты","folder",.playlists),("SSN Connect","cable.connector",.connect),("Таймер сна","moon",.sleep)].enumerated()),id:\.offset){i,item in Button{menu=false;sheet=item.2}label:{Label(item.0,systemImage:item.1).font(.subheadline.weight(.medium)).padding(12).background(Color(hex:0x25212b),in:Capsule())}.offset(x:-CGFloat([0,16,24,24,16,0][i])).transition(.scale(scale:0.2,anchor:.topTrailing).combined(with:.opacity))}}.padding(.top,12).padding(.trailing,18)}
}
struct ArtworkView:View {let url:URL?;var size:CGFloat
    var body:some View {Group{if let url,url.isFileURL,let image=UIImage(contentsOfFile:url.path){Image(uiImage:image).resizable().scaledToFill()}else if let url{AsyncImage(url:url){phase in if let image=phase.image{image.resizable().scaledToFill()}else{placeholder}}}else{placeholder}}.frame(width:size,height:size).clipShape(RoundedRectangle(cornerRadius:size/7))}
    private var placeholder:some View {ZStack{Color(hex:0x342843);Image(systemName:"music.note").foregroundStyle(accent)}}
}
struct SongRow:View {let song:Song,url:URL?,play:()->Void,heart:()->Void;@State private var pulse=false
    var body:some View {HStack(spacing:12){Button(action:play){ArtworkView(url:url,size:48)}.buttonStyle(.plain).accessibilityLabel("Воспроизвести \(song.title)").disabled(!song.available);Button(action:play){VStack(alignment:.leading,spacing:4){Text(song.title).font(.system(size:15,weight:.semibold)).lineLimit(1);HStack(spacing:5){Text(song.artist.isEmpty ? "Неизвестный исполнитель":song.artist).lineLimit(1);Text("·");Text(song.localName != nil ? "На iPhone":song.source == "local" ? "На ПК":"Онлайн").fixedSize()}.font(.caption2).foregroundStyle(muted)}.frame(maxWidth:.infinity,alignment:.leading)}.buttonStyle(.plain).disabled(!song.available);Button{withAnimation(.spring(response:0.25,dampingFraction:0.36)){pulse=true};heart();DispatchQueue.main.asyncAfter(deadline:.now()+0.28){withAnimation{pulse=false}}}label:{Image(systemName:song.favorite ? "heart.fill":"heart").foregroundStyle(song.favorite ? accent:muted).font(.system(size:21)).scaleEffect(pulse ? 1.35:1).frame(width:44,height:44)}.buttonStyle(.plain)}.padding(.vertical,3).opacity(song.available ? 1:0.6)}
}
@MainActor struct NowPanel:View { @ObservedObject var model:MusicModel; @ObservedObject var audio:Audio;var onEQ:()->Void
    var body:some View {VStack(spacing:14){HStack{Circle().fill(audio.playing ? accent:muted).frame(width:6,height:6);Text("СЕЙЧАС ИГРАЕТ").font(.system(size:10,weight:.semibold)).tracking(2.4).foregroundStyle(muted);Spacer()};HStack{Image(systemName:"speaker.wave.2").foregroundStyle(muted);Slider(value:$audio.volume,in:0...1).tint(accent).onChange(of:audio.volume){_ in model.settings()};Text("\(Int(audio.volume*100))%").font(.caption.monospacedDigit()).foregroundStyle(muted)}
        GeometryReader{g in
            let side=min(g.size.width,g.size.height)
            ZStack{
                Circle().stroke(accent.opacity(0.12),lineWidth:1).frame(width:side*0.94,height:side*0.94)
                Circle().stroke(accent.opacity(0.06),lineWidth:1).frame(width:side*0.99,height:side*0.99)
                if model.outline && audio.isLocal{Outline(level:audio.level).stroke(accent.opacity(0.8),lineWidth:1.5).frame(width:side*0.86,height:side*0.86)}
                ZStack{RoundedRectangle(cornerRadius:17).fill(Color(hex:0x2d233b));if let cover=model.cover{Image(uiImage:cover).resizable().scaledToFill().transition(.opacity).id(ObjectIdentifier(cover))}else{Image(systemName:"music.note").font(.system(size:side*0.2)).foregroundStyle(accent)}}.frame(width:side*0.72,height:side*0.72).clipShape(RoundedRectangle(cornerRadius:17))
            }.frame(maxWidth:.infinity,maxHeight:.infinity)
        }.aspectRatio(1,contentMode:.fit).frame(maxWidth:310).frame(maxWidth:.infinity)

        HStack(spacing:12){VStack(alignment:.leading,spacing:4){Text(model.current?.title ?? "").font(.system(size:24,weight:.bold)).lineLimit(2).minimumScaleFactor(0.75);Text(model.current?.artist ?? "").foregroundStyle(muted).font(.subheadline).lineLimit(1)};Spacer(minLength:4);Button{if let song=model.current{Task{await model.heart(song)}}}label:{Image(systemName:model.currentFavorite ? "heart.fill":"heart").font(.system(size:24)).foregroundStyle(accent).frame(width:44,height:44)}}
        HStack(spacing:12){control("shuffle",selected:model.shuffle){model.shuffle.toggle()};control("backward.end.fill"){model.previous()};Button{audio.toggle()}label:{Image(systemName:audio.playing ? "pause.fill":"play.fill").font(.system(size:24,weight:.semibold)).frame(width:64,height:64).foregroundStyle(Color(hex:0x17111f)).background(accent,in:Circle())};control("forward.end.fill"){model.next()};control("repeat.1",selected:model.repeatOne){model.repeatOne.toggle()}}
        HStack{Button(action:onEQ){Label("EQ",systemImage:"slider.horizontal.3")};Spacer();Button{withAnimation(.easeInOut(duration:0.3)){model.expanded=false}}label:{Label("Свернуть",systemImage:"chevron.down")}}.font(.caption.weight(.medium)).foregroundStyle(muted).padding(.vertical,4)
        Timeline(audio:audio)
        if !audio.isLocal{Text("Сетевой поток · EQ и спектр доступны для локальных файлов").font(.system(size:10)).foregroundStyle(muted)}
        if !audio.error.isEmpty{Text(audio.error).font(.caption).foregroundStyle(muted)}
    }.padding(.vertical,2)}
    private func control(_ icon:String,selected:Bool=false,action:@escaping()->Void)->some View{Button(action:action){Image(systemName:icon).font(.system(size:18,weight:.medium)).foregroundStyle(selected ? accent:ink).frame(maxWidth:.infinity,minHeight:44)}}
}
struct Outline:Shape {var level:[Double]
    func path(in r:CGRect)->Path{let cx=r.midX,cy=r.midY;var p=Path();for i in 0...192{let a=Double(i)/192*2*Double.pi,x=cos(a),y=sin(a),s=pow(pow(abs(x),10)+pow(abs(y),10),-0.1);let index=min(max(0,level.count-1),Int(Double(i%192)/192*Double(level.count)));let value=level.isEmpty ? 0:level[index];let radius=min(r.width,r.height)*0.45*s+CGFloat(2+value*14);let pt=CGPoint(x:cx+CGFloat(x)*radius,y:cy+CGFloat(y)*radius);i==0 ? p.move(to:pt):p.addLine(to:pt)};p.closeSubpath();return p}
}
@MainActor struct Timeline:View{@ObservedObject var audio:Audio;@State private var editing=false; @State private var value=0.0
    var body:some View{VStack(spacing:2){Slider(value:Binding(get:{editing ? value:min(audio.position,max(1,audio.duration))},set:{value=$0}),in:0...max(1,audio.duration),onEditingChanged:{on in if on{value=audio.position;editing=true}else{audio.seek(value);editing=false}}).tint(accent).disabled(audio.duration<=0);HStack{Text(time(editing ? value:audio.position));Spacer();Text(time(audio.duration))}.font(.caption.monospacedDigit()).foregroundStyle(muted)}}
    private func time(_ t:Double)->String{let s=Int(max(0,t.isFinite ? t:0));return String(format:"%d:%02d",s/60,s%60)}
}
@MainActor struct CompactPlayer:View{@ObservedObject var model:MusicModel;@ObservedObject var audio:Audio;let song:Song;var onEQ:()->Void
    var body:some View {VStack(spacing:2){HStack(spacing:10){Button{withAnimation(.easeInOut(duration:0.3)){model.tab="home";model.selectedPlaylist=nil;model.expanded=true}}label:{HStack(spacing:10){ArtworkView(url:model.artURL(song),size:44);VStack(alignment:.leading,spacing:3){Text(song.title).font(.subheadline.weight(.semibold)).lineLimit(1);Text(song.artist).font(.caption).foregroundStyle(muted).lineLimit(1)};Spacer(minLength:0)}}.buttonStyle(.plain);Button{audio.toggle()}label:{Image(systemName:audio.playing ? "pause.fill":"play.fill").frame(width:44,height:44)};Button{model.next()}label:{Image(systemName:"forward.end.fill").frame(width:44,height:44)}}.font(.system(size:20));Timeline(audio:audio)}.padding(.horizontal,16).padding(.top,6).background(Color(hex:0x211e27))}
}
@MainActor struct SourcesSheet:View{@ObservedObject var model:MusicModel
    var body:some View {Form{Section("Подключение к ПК"){TextField("https://имя.сеть.ts.net",text:$model.address).textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL);SecureField("Ключ Mobile Bridge",text:$model.key).textInputAutocapitalization(.never).autocorrectionDisabled();Button("Подключить и сохранить"){Task{await model.saveBridge()}};Button("Восстановить источники"){Task{await model.restore()}};Text("Доступ через приватный HTTPS-шлюз. Токен Яндекс Музыки остаётся на компьютере.").font(.footnote);if !model.message.isEmpty{Text(model.message).font(.footnote)}}}.navigationTitle("Источники").navigationBarTitleDisplayMode(.inline).tint(accent)}
}
@MainActor struct PlaylistSheet:View{@ObservedObject var model:MusicModel;@Environment(\.dismiss) private var dismiss
    var body:some View {List{if model.playlists.isEmpty{Text("Подключи медиатеку ПК или импортируй плейлист.")};ForEach(model.playlists){p in Button{model.tab="all";model.selectedPlaylist=p.id;dismiss()}label:{HStack{Text(p.name);Spacer();Text("\(p.tracks.count)").foregroundStyle(muted)}}}}.navigationTitle("Плейлисты").navigationBarTitleDisplayMode(.inline).tint(accent)}
}
@MainActor struct ImportSheet:View{@ObservedObject var model:MusicModel;@State private var url="";@Environment(\.dismiss) private var dismiss
    var body:some View {Form{TextField("Ссылка Яндекс Музыки",text:$url).textInputAutocapitalization(.never).autocorrectionDisabled();Button("Импортировать"){Task{await model.importPlaylist(url);if model.message.isEmpty{dismiss()}}}.disabled(url.isEmpty || model.busy);if model.busy{ProgressView()};Text(model.message).font(.footnote)}.navigationTitle("Импорт").navigationBarTitleDisplayMode(.inline).tint(accent)}
}
@MainActor struct EQSheet:View{@ObservedObject var model:MusicModel;@ObservedObject var audio:Audio
    var body:some View{Form{Section("Оформление"){Toggle("Цвет по обложке",isOn:$model.autoColor);Toggle("Градиент",isOn:$model.gradient);Toggle("Cover Outline",isOn:$model.outline)};Section("Звук"){Text("EQ и тональность работают с локальными файлами. Настройки потока пока ограничены громкостью и скоростью.").font(.footnote);ForEach(0..<10,id:\.self){i in HStack{Text(["31","62","125","250","500","1k","2k","4k","8k","16k"][i]).font(.caption).frame(width:32,alignment:.leading);Slider(value:Binding(get:{audio.gains[i]},set:{audio.gains[i]=$0;model.settings()}),in:-12...12,step:1);Text("\(Int(audio.gains[i])) dB").font(.caption.monospacedDigit()).frame(width:45)}};Button("Сбросить EQ"){audio.gains=Array(repeating:0,count:10);model.settings()};HStack{Text("Скорость");Slider(value:$audio.rate,in:0.5...2,step:0.05);Text(String(format:"%.2fx",audio.rate)).font(.caption)};HStack{Text("Тональность");Slider(value:$audio.semitones,in:-6...6,step:1);Text("\(Int(audio.semitones))").font(.caption)}}}.navigationTitle("Настройки звука").navigationBarTitleDisplayMode(.inline).tint(accent).onChange(of:model.autoColor){_ in model.settings()}.onChange(of:model.gradient){_ in model.settings()}.onChange(of:model.outline){_ in model.settings()}.onChange(of:audio.rate){_ in model.settings()}.onChange(of:audio.semitones){_ in model.settings()}}
}

struct AnimatedLogo:View{
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var animate=false
    var body:some View{RoundedRectangle(cornerRadius:12).fill(accent).overlay{Text("S").font(.system(size:30,weight:.black)).foregroundStyle(LinearGradient(colors:animate ? [Color(hex:0x9a2866),Color(hex:0x22133e),Color(hex:0x572390)]:[Color(hex:0x22133e),Color(hex:0x713aa7),Color(hex:0x9a2866)],startPoint:.topLeading,endPoint:.bottomTrailing))}.onAppear{if !reduceMotion{withAnimation(.easeInOut(duration:3).repeatForever(autoreverses:true)){animate=true}}}.accessibilityHidden(true)}
}
@MainActor struct USBConnectSheet:View{@ObservedObject var model:MusicModel
    var body:some View{Form{Section("Подключение"){Label(model.usbConnected ? "USB подключён":"USB не подключён",systemImage:model.usbConnected ? "checkmark.circle.fill":"cable.connector").foregroundStyle(model.usbConnected ? Color.green:muted);if !model.usbHost.isEmpty{Text(model.usbHost)};Text("Добавлено за сеанс: \(model.usbImported)");Button("Проверить подключение"){Task{await model.scanUSB()}}};Section("Как передать музыку"){Text("Подключи iPhone кабелем, разблокируй и подтверди доверие к ПК. Запусти SSN USB Companion на Windows. Выбери аудиофайлы — они появятся в медиатеке iPhone. Держи приложение открытым для уведомлений и импорта.");Text("Можно также скопировать файлы через Apple Devices → Файлы → SSN.music, затем импортировать их кнопкой + из приложения «Файлы».").font(.footnote)}}.navigationTitle("SSN Connect").navigationBarTitleDisplayMode(.inline).tint(accent)}
}
@MainActor struct SleepSheet:View{@ObservedObject var model:MusicModel;@Environment(\.dismiss) private var dismiss
    var body:some View{Form{Section("Остановка музыки"){ForEach([15,30,45,60,90],id:\.self){n in Button{model.setSleep(n);dismiss()}label:{HStack{Text("Через \(n) мин.");Spacer();if model.sleepMinutes==n{Image(systemName:"checkmark")}}}};Button("Отключить таймер"){model.setSleep(0);dismiss()}}}.navigationTitle("Таймер сна").tint(accent)}
}
